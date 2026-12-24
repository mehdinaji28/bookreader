"""Share one in-flight operation per target. Only explicit stop cancels it."""
import asyncio
from collections.abc import Awaitable, Callable

from .translation_repository import TranslationKey, TranslationRepository, Version


class TranslationManager:
    def __init__(self, repository: TranslationRepository):
        self.repository = repository
        self._jobs: dict[TranslationKey, asyncio.Task] = {}
        self._cancelled = set()
        self._closed = False

    async def translate(self, key: TranslationKey, generate: Callable[[], Awaitable[Version]],
                        *, restart: bool = False) -> Version:
        if self._closed:
            raise RuntimeError("Document closed")
        task = self._jobs.get(key)
        if task is None or task.done():
            entry = self.repository.read(key)
            if entry.current is not None and not restart:
                return entry.current
            task = asyncio.create_task(self._run(key, generate, entry.revision))
            self._jobs[key] = task
            task.add_done_callback(lambda done: self._forget(key, done))
        elif restart:
            raise ValueError("Translation already running")
        return await asyncio.shield(task)

    def _forget(self, key, task):
        self._cancelled.discard(task)
        if self._jobs.get(key) is task:
            del self._jobs[key]
        if not task.cancelled():
            task.exception()  # A disconnected observer may no longer be awaiting it.

    async def _run(self, key, generate, revision):
        repo = self.repository
        queued = repo.transition(key, "queued", expected=revision)
        active = repo.transition(key, "translating", expected=queued.revision)
        try:
            result = await generate()
            if self._closed or asyncio.current_task() in self._cancelled:
                raise asyncio.CancelledError
            repo.save(key, result, expected=active.revision)
            return result
        except (Exception, asyncio.CancelledError) as exc:
            if not self._closed and repo.read(key).revision == active.revision:
                state = "stopped" if isinstance(exc, asyncio.CancelledError) else "failed"
                repo.transition(key, state, expected=active.revision)
            raise

    def cancel(self, key: TranslationKey):
        if task := self._jobs.get(key):
            if task.cancel():
                self._cancelled.add(task)

    def close(self):
        self._closed = True
        for task in self._jobs.values():
            task.cancel()
        self.repository.close()
