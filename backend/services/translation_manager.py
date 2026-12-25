"""Share one in-flight operation per target. Only explicit stop cancels it."""
import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable

from fastapi.concurrency import run_in_threadpool

from .translation_repository import TranslationKey, TranslationRepository, Version


class WorkGroup:
    def __init__(self):
        self.jobs = {}
        self.listeners = defaultdict(set)
        self.cancelled = set()
        self.generating = set()


class TranslationManager:
    def __init__(self, repository: TranslationRepository, group=None):
        self.repository = repository
        self.group = group or WorkGroup()
        self._jobs = self.group.jobs
        self._cancelled = self.group.cancelled
        self._closed = False
        self.owned = set()

    async def recover_abandoned(self, key, entry):
        """A failed terminal write can leave a busy row after its task exited."""
        if entry.state not in {"queued", "translating"}:
            return entry
        # Inspect the shared job registry on the event loop, not in a SQL worker.
        task = self._jobs.get(key)
        if task is not None and not task.done():
            return entry
        try:
            return await run_in_threadpool(self.repository.transition, key, "stopped",
                                           expected=entry.revision)
        except ValueError:
            # Another reader may have recovered or edited the same row first.
            latest = await run_in_threadpool(self.repository.read, key)
            if latest.revision == entry.revision:
                raise
            return latest

    async def translate(self, key: TranslationKey, generate: Callable[[], Awaitable[Version]],
                        *, restart: bool = False, expected: int | None = None) -> Version:
        if self._closed:
            raise RuntimeError("Document closed")
        task = self._jobs.get(key)
        if task is None or task.done():
            task = asyncio.create_task(self._run(key, generate, restart, expected))
            self._jobs[key] = task
            self.owned.add(task)
            task.add_done_callback(lambda done: self._forget(key, done))
        elif restart:
            raise ValueError("ترجمهٔ این بند در حال اجراست.")
        return await asyncio.shield(task)

    def _forget(self, key, task):
        self.owned.discard(task)
        self._cancelled.discard(task)
        if self._jobs.get(key) is task:
            del self._jobs[key]
        if not task.cancelled():
            task.exception()  # A disconnected observer may no longer be awaiting it.

    async def _run(self, key, generate, restart, expected):
        repo = self.repository
        entry = await run_in_threadpool(repo.read, key)
        if expected is not None and entry.revision != expected:
            raise ValueError("ترجمه تغییر کرده است. نتیجهٔ تازه را بررسی و دوباره تأیید کنید.")
        if entry.current is not None and not restart:
            return entry.current
        revision = entry.revision
        try:
            for state in ("queued", "translating"):
                updated = await run_in_threadpool(repo.transition, key, state, expected=revision)
                revision = updated.revision
                if asyncio.current_task() in self._cancelled:
                    raise asyncio.CancelledError
            task = asyncio.current_task()
            self.group.generating.add(task)
            try:
                result = await generate()
            finally:
                self.group.generating.discard(task)
            if self._closed or asyncio.current_task() in self._cancelled:
                raise asyncio.CancelledError
            await run_in_threadpool(repo.save, key, result, expected=revision)
            return result
        except (Exception, asyncio.CancelledError) as exc:
            if not self._closed and revision != entry.revision:
                latest = await run_in_threadpool(repo.read, key)
                if latest.revision == revision:
                    state = "stopped" if isinstance(exc, asyncio.CancelledError) else "failed"
                    await run_in_threadpool(repo.transition, key, state, expected=revision)
            raise

    def cancel(self, key: TranslationKey):
        if task := self._jobs.get(key):
            self._cancelled.add(task)
            if task in self.group.generating:
                task.cancel()

    def close(self):
        self._closed = True
        for task in self.owned:
            task.cancel()
        self.repository.close()
