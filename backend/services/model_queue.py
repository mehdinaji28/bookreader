"""Single local inference slot, FIFO within foreground/background priorities."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager


class ModelQueue:
    def __init__(self):
        self._busy = False
        self._foreground = deque()
        self._background = deque()

    def _release(self):
        for queue in (self._foreground, self._background):
            while queue:
                waiter = queue.popleft()
                if not waiter.done():
                    waiter.set_result(None)
                    return
        self._busy = False

    @asynccontextmanager
    async def slot(self, background=False):
        if self._busy:
            waiter = asyncio.get_running_loop().create_future()
            queue = self._background if background else self._foreground
            queue.append(waiter)
            try:
                await waiter
            except asyncio.CancelledError:
                if not waiter.cancelled():
                    # Ownership was transferred just before this task was cancelled.
                    self._release()
                raise
        else:
            self._busy = True
        try:
            yield
        finally:
            self._release()


model_queue = ModelQueue()
