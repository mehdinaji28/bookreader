"""Document-scoped paragraph translation, resume checkpoints and NDJSON events."""
import asyncio
from dataclasses import dataclass, field
from time import monotonic
from uuid import uuid4

import httpx
from fastapi.concurrency import run_in_threadpool

from . import ollama_service as ollama
from .glossary import select_terms
from .markers import restore_markers
from .paragraph_prompt import PROMPT_VERSION, select_context
from .table_translation import translate_table
from .translation_repository import TranslationKey, Version


@dataclass(eq=False)
class Job:
    id: str = field(default_factory=lambda: str(uuid4()))
    events: asyncio.Queue = field(default_factory=asyncio.Queue)
    stopped: bool = False
    key: TranslationKey | None = None
    worker: asyncio.Task | None = None

    def send(self, name, **details):
        self.events.put_nowait({"type": name, "job_id": self.id,
                                "paragraph_id": self.key.paragraph_id if self.key else None,
                                **details})


def resume_prefix(draft):
    # A token may end inside a word, including a Persian compound with a ZWNJ.
    # Ask for the whole trailing word again instead of guessing its boundary.
    for i in range(len(draft) - 1, -1, -1):
        if draft[i].isspace():
            return draft[:i + 1]
    return ""


def _visible(text):
    """Whether a reader would see anything of it: not only spaces, line breaks and direction marks."""
    return any(c.isprintable() and not c.isspace() for c in text)


def join_partial(prefix, suffix):
    # Some models replay the entire checkpoint before continuing.
    if prefix and prefix[-1].isspace():
        # Compare words only. Keep the original formatting on both sides.
        words = prefix.split()
        parts = suffix.split(None, len(words))
        if parts[:len(words)] == words:
            return prefix + (parts[-1] if len(parts) > len(words) else "")
        if len(parts) <= len(words) and " ".join(words).startswith(" ".join(parts)):
            return prefix  # A streamed echo may still be incomplete.
        return prefix + suffix.lstrip()
    if prefix and suffix.startswith(prefix):
        return suffix
    return prefix + suffix


class ParagraphTranslation:
    def __init__(self, index, manager, glossary):
        self.index = index
        self.glossary = glossary
        self.manager = manager
        self.repo = manager.repository
        self.jobs = {}
        self.listeners = manager.group.listeners
        self.refinements = set()

    def entry(self, key, e=None):
        e = e or self.repo.read(key)
        v = e.current
        return dict(revision=e.revision, state=e.state, text=v.text if v else "",
                    translated_cells=v.cells if v else None,
                    kind=v.kind if v else None, model=v.model if v else None,
                    partial=e.partial, can_undo=e.previous is not None)

    async def rows(self, page, paragraphs, language, physical):
        result = []
        keys = [TranslationKey.for_paragraph(p, language) for p in paragraphs]
        entries = await run_in_threadpool(self.repo.read_many, keys)
        for key, p in zip(keys, paragraphs, strict=True):
            entry = await self.manager.recover_abandoned(key, entries[key])
            pieces = [physical[s.start:s.end] for s in p.sources if s.page == page]
            result.append(dict(paragraph_id=p.paragraph_id, source="\n\n".join(pieces),
                               pages=list(dict.fromkeys(s.page for s in p.sources)),
                               block_kind=p.kind, translatable=p.translatable, **self.entry(key, entry)))
        return result

    async def _generate(self, p, key, req):
        terms = await run_in_threadpool(self.glossary.read, key.language)
        subject = await run_in_threadpool(self.glossary.storage.subject)
        if p.kind == "table":
            return await translate_table(p.cells, key.language, req.model, req.background, terms, subject)
        terms = select_terms(p.text, terms)
        active = await run_in_threadpool(self.repo.read, key)
        draft = active.partial if req.action == "resume" else ""
        options = ollama.generation_options()
        model = req.model
        if draft:
            previous = active.attempt or {}
            if previous.get("model"):
                model = await ollama._resolve_model(req.model)
            if (previous.get("prompt") != PROMPT_VERSION or previous.get("options") != options
                    or previous.get("model") != model):
                raise ValueError("مدل یا تنظیمات تغییر کرده است. برای ترجمهٔ تازه «از اول» را بزنید.")
            # One paragraph never mixes two subjects, or the old and the new translation of a term.
            changed = ("موضوع کتاب" if previous.get("subject") != subject else
                       "واژه‌نامهٔ این بند" if previous.get("glossary", {}) != terms else "")
            if changed and req.paragraph_id is not None:
                raise ValueError(f"{changed} تغییر کرده است. برای ترجمهٔ تازه «از اول» را بزنید.")
            if changed:
                # A page has no "start over" for one paragraph, so the page does it. The old draft
                # stays in the database until the first visible text takes its place.
                draft = ""
        elif active.partial:
            await run_in_threadpool(self.repo.checkpoint, key, "", None, active.revision)
        prefix = resume_prefix(draft)
        neighbors = await run_in_threadpool(self.index.neighbors, p)
        before, after = select_context(p, neighbors)
        usage = ollama.GenerationUsage()
        suffix = ""
        current = prefix
        last_saved = draft
        last_time = monotonic()

        async def checkpoint():
            attempt = {"model": usage.model or model, "prompt": PROMPT_VERSION, "options": options}
            if terms:
                attempt["glossary"] = terms
            if subject:
                attempt["subject"] = subject
            await run_in_threadpool(self.repo.checkpoint, key, current, attempt, active.revision)

        try:
            async for token in ollama.stream_translate(
                p.text, key.language, model, before, after, prefix,
                usage=usage, paragraph=True, background=req.background, glossary=terms,
                subject=subject
            ):
                suffix += token
                current = join_partial(prefix, suffix)
                if current == prefix:
                    continue
                if current != last_saved and monotonic() - last_time >= 2 and _visible(current):
                    await checkpoint()
                    last_time, last_saved = monotonic(), current
                for listener in self.listeners.get(key, ()):
                    listener.send("token", text=token, partial=current)
            ollama.validate_generation(usage.done, usage.done_reason, current[len(prefix):])
        except (Exception, asyncio.CancelledError):
            if current != prefix and current != last_saved and _visible(current):
                await checkpoint()
            raise
        return Version(restore_markers(p.text, current), model=usage.model, prompt_version=PROMPT_VERSION,
                       settings=tuple((k, str(v)) for k, v in options.items()))

    def stop(self, job):
        if job.stopped:
            return
        job.stopped = True
        listeners = self.listeners.get(job.key)
        if listeners and job in listeners:
            listeners.remove(job)
            if listeners:
                # The shared generation is shielded from this observer's cancellation.
                job.worker.cancel()
            else:
                self.manager.cancel(job.key)

    async def release(self):
        # A second reader may still be consuming our generation. Wait for it
        # before closing the original reader's index and undo file.
        for task in self.refinements:
            task.cancel()
        for job in self.jobs.values():
            self.stop(job)
        owned = tuple(self.manager.owned)
        if owned:
            await asyncio.gather(*(asyncio.shield(task) for task in owned), return_exceptions=True)
        self.manager.close()

    def close(self):
        for task in self.refinements:
            task.cancel()
        for job in self.jobs.values():
            self.stop(job)
        self.manager.close()

    async def _produce(self, job, paragraphs, req):
        try:
            for p in paragraphs:
                if job.stopped:
                    break
                if not p.translatable:
                    continue
                key = job.key = TranslationKey.for_paragraph(p, req.target_lang)
                entry = await run_in_threadpool(self.repo.read, key)
                entry = await self.manager.recover_abandoned(key, entry)
                if job.stopped:
                    break
                if req.background and (entry.current or entry.state in {"failed", "stopped"}):
                    continue
                retry_single = (req.paragraph_id is not None and req.action == "resume"
                                and entry.state in {"failed", "stopped"})
                # Retrying an interrupted replacement can overwrite a successful edit too.
                replace = req.action == "restart" or (retry_single and entry.current is not None)
                if replace and req.expected_revisions.get(p.paragraph_id) != entry.revision:
                    raise ValueError("ترجمه تغییر کرده است. نتیجهٔ تازه را بررسی و دوباره تأیید کنید.")
                if entry.current and not replace:
                    job.send("paragraph_done", entry=self.entry(key, entry))
                    continue
                self.listeners[key].add(job)
                try:
                    job.send("start", entry=self.entry(key, entry))
                    await self.manager.translate(
                        key, lambda: self._generate(p, key, req),
                        restart=replace,
                        expected=entry.revision if replace or retry_single else None,
                    )
                    if job.stopped:
                        break
                    job.send("paragraph_done", entry=await run_in_threadpool(self.entry, key))
                finally:
                    listeners = self.listeners.get(key)
                    if listeners is not None:
                        listeners.discard(job)
                        if not listeners:
                            del self.listeners[key]
            job.send("stopped" if job.stopped else "done")
        except asyncio.CancelledError:
            job.send("stopped", entry=await self._safe_entry(job.key))
        except Exception as exc:
            if isinstance(exc, (httpx.ConnectError, ollama.OllamaUnavailable)):
                message = "ارتباط با Ollama برقرار نشد. اجرای ollama serve را بررسی کنید."
            elif isinstance(exc, httpx.TimeoutException):
                message = "مهلت پاسخ مدل تمام شد."
            else:
                message = str(exc) or "ترجمه کامل نشد."
            job.send("error", message=message, entry=await self._safe_entry(job.key))

    async def _safe_entry(self, key):
        # A snapshot is optional. Its failure must not suppress the terminal event.
        try:
            return await run_in_threadpool(self.entry, key) if key else None
        except Exception:
            return None

    async def stream(self, paragraphs, req):
        job = Job()
        self.jobs[job.id] = job
        worker = job.worker = asyncio.create_task(self._produce(job, paragraphs, req))
        try:
            yield dict(type="job", job_id=job.id, paragraph_id=None)
            while True:
                event = await job.events.get()
                yield event
                if event["type"] in {"done", "stopped", "error"}:
                    break
        finally:
            self.jobs.pop(job.id, None)
            if not worker.done():
                self.stop(job)
                worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def _refine(self, p, req, draft, disconnected):
        model = await ollama._resolve_model(req.model)
        terms = select_terms(p.text, await run_in_threadpool(self.glossary.read, req.target_lang))
        subject = await run_in_threadpool(self.glossary.storage.subject)
        task = asyncio.create_task(ollama.refine_translation(
            p.text, draft, req.target_lang, model, strict=True, glossary=terms,
            subject=subject))
        self.refinements.add(task)
        try:
            while not task.done():
                if disconnected and await disconnected():
                    raise asyncio.CancelledError
                await asyncio.wait({task}, timeout=.2)
            if disconnected and await disconnected():
                raise asyncio.CancelledError
            return Version(restore_markers(p.text, task.result(), draft), "refined", model, "refine-v1",
                           tuple((k, str(v)) for k, v in ollama.generation_options(0.35).items()))
        finally:
            self.refinements.discard(task)
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def change(self, p, req, disconnected=None):
        if p.kind == "table" and req.action != "undo":
            raise ValueError("ویرایش متنی و روان‌سازی برای جدول در دسترس نیست.")
        key = TranslationKey.for_paragraph(p, req.target_lang)
        entry = await run_in_threadpool(self.repo.read, key)
        if entry.revision != req.revision or entry.current is None or self.listeners.get(key):
            raise ValueError("نسخه تغییر کرده یا ترجمه در حال اجراست.")
        if req.action == "undo":
            await run_in_threadpool(self.repo.undo, key, expected=req.revision)
        else:
            if req.action == "refine":
                version = await self._refine(p, req, entry.current.text, disconnected)
            else:
                version = Version(req.text, "edited")
            await run_in_threadpool(self.repo.save, key, version, expected=req.revision)
        return await run_in_threadpool(self.entry, key)
