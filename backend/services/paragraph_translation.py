"""Document-scoped paragraph translation, resume checkpoints and NDJSON events."""
import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
from fastapi.concurrency import run_in_threadpool

from . import ollama_service as ollama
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
    def __init__(self, index, manager):
        self.index = index
        self.manager = manager
        self.repo = manager.repository
        self.jobs = {}
        self.listeners = defaultdict(set)
        self.partials = {}
        self.refinements = set()

    def entry(self, key):
        e = self.repo.read(key)
        v = e.current
        return dict(revision=e.revision, state=e.state, text=v.text if v else "",
                    translated_cells=v.cells if v else None,
                    kind=v.kind if v else None, model=v.model if v else None,
                    partial=self.partials.get(key, ""), can_undo=e.previous is not None)

    def rows(self, page, paragraphs, language, physical):
        result = []
        for p in paragraphs:
            key = TranslationKey.for_paragraph(p, language)
            pieces = [physical[s.start:s.end] for s in p.sources if s.page == page]
            result.append(dict(paragraph_id=p.paragraph_id, source="\n\n".join(pieces),
                               pages=list(dict.fromkeys(s.page for s in p.sources)),
                               block_kind=p.kind, **self.entry(key)))
        return result

    async def _generate(self, p, key, req):
        if p.kind == "table":
            return await translate_table(p.cells, key.language, req.model, req.background)
        if req.action != "resume":
            self.partials.pop(key, None)
        prefix = resume_prefix(self.partials.get(key, ""))
        neighbors = await run_in_threadpool(self.index.neighbors, p)
        before, after = select_context(p, neighbors)
        usage = ollama.GenerationUsage()
        suffix = ""
        current = prefix
        async for token in ollama.stream_translate(
            p.text, key.language, req.model, before, after, prefix,
            usage=usage, paragraph=True, background=req.background
        ):
            suffix += token
            current = join_partial(prefix, suffix)
            if current == prefix:
                continue
            self.partials[key] = current
            for listener in self.listeners.get(key, ()):
                listener.send("token", text=token, partial=current)
        ollama.validate_generation(usage.done, usage.done_reason,
                                   current[len(prefix):])
        return Version(current, model=usage.model,
                       prompt_version=PROMPT_VERSION, settings=(("num_ctx", str(ollama.NUM_CTX)),))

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

    def close(self):
        for task in self.refinements:
            task.cancel()
        for job in self.jobs.values():
            self.stop(job)
        self.manager.close()
        self.partials.clear()

    async def _produce(self, job, paragraphs, req):
        try:
            for p in paragraphs:
                if job.stopped:
                    break
                if not p.translatable:
                    continue
                key = job.key = TranslationKey.for_paragraph(p, req.target_lang)
                entry = self.repo.read(key)
                if req.background and (entry.current or entry.state in {"failed", "stopped"}):
                    continue
                retry_single = (req.paragraph_id and req.action == "resume"
                                and entry.state in {"failed", "stopped"})
                if entry.current and req.action != "restart" and not retry_single:
                    job.send("paragraph_done", entry=self.entry(key))
                    continue
                self.listeners[key].add(job)
                job.send("start", entry=self.entry(key))
                try:
                    await self.manager.translate(
                        key, lambda: self._generate(p, key, req),
                        restart=req.action == "restart" or bool(retry_single and entry.current),
                    )
                    if job.stopped:
                        break
                    self.partials.pop(key, None)
                    job.send("paragraph_done", entry=self.entry(key))
                finally:
                    listeners = self.listeners.get(key)
                    if listeners is not None:
                        listeners.discard(job)
                        if not listeners:
                            del self.listeners[key]
            job.send("stopped" if job.stopped else "done")
        except asyncio.CancelledError:
            job.send("stopped", entry=self.entry(job.key) if job.key else None)
        except Exception as exc:
            if isinstance(exc, (httpx.ConnectError, ollama.OllamaUnavailable)):
                message = "ارتباط با Ollama برقرار نشد. اجرای ollama serve را بررسی کنید."
            elif isinstance(exc, httpx.TimeoutException):
                message = "مهلت پاسخ مدل تمام شد."
            else:
                message = str(exc) or "ترجمه کامل نشد."
            job.send("error", message=message, entry=self.entry(job.key) if job.key else None)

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
        task = asyncio.create_task(ollama.refine_translation(
            p.text, draft, req.target_lang, model, strict=True))
        self.refinements.add(task)
        try:
            while not task.done():
                if disconnected and await disconnected():
                    raise asyncio.CancelledError
                await asyncio.wait({task}, timeout=.2)
            if disconnected and await disconnected():
                raise asyncio.CancelledError
            return Version(task.result(), "refined", model, "refine-v1")
        finally:
            self.refinements.discard(task)
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def change(self, p, req, disconnected=None):
        if p.kind == "table" and req.action != "undo":
            raise ValueError("ویرایش متنی و روان‌سازی برای جدول در دسترس نیست.")
        key = TranslationKey.for_paragraph(p, req.target_lang)
        entry = self.repo.read(key)
        if entry.revision != req.revision or entry.current is None or self.listeners.get(key):
            raise ValueError("نسخه تغییر کرده یا ترجمه در حال اجراست.")
        if req.action == "undo":
            self.repo.undo(key, expected=req.revision)
        else:
            if req.action == "refine":
                version = await self._refine(p, req, entry.current.text, disconnected)
            else:
                version = Version(req.text, "edited", entry.current.model)
            self.repo.save(key, version, expected=req.revision)
        self.partials.pop(key, None)
        return self.entry(key)
