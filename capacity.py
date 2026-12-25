import asyncio
from contextlib import asynccontextmanager


class Busy(Exception):
    pass


class Admission:
    """Per event loop. Count requests before the first await, including waiters."""
    def __init__(self, active=64, queued=64, timeout=5):
        self.slots = asyncio.BoundedSemaphore(active)
        self.limit = active + queued
        self.timeout = timeout
        self.pending = self.rejected = self.peak = 0

    @asynccontextmanager
    async def slot(self):
        if self.pending >= self.limit:
            self.rejected += 1
            raise Busy
        self.pending += 1
        self.peak = max(self.peak, self.pending)
        try:
            try:
                async with asyncio.timeout(self.timeout):
                    await self.slots.acquire()
            except TimeoutError:
                self.rejected += 1
                raise Busy from None
            try:
                yield
            finally:
                self.slots.release()
        finally:
            self.pending -= 1
