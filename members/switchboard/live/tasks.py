"""Background work that is kept alive until it ends, and whose crash is logged instead of vanishing."""

import asyncio
import logging

log = logging.getLogger("live")


class Tasks:
    def __init__(self):
        self.running = set()

    def spawn(self, coro):
        t = asyncio.create_task(coro)
        self.running.add(t)
        t.add_done_callback(self._done)
        return t

    def _done(self, t):
        self.running.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error("background task failed: %r", t.exception())

    async def settle(self, limit=20):
        """Waits until nothing is running (for tests, and a clean stop). After `limit` seconds it fails, naming what is still running and where, instead of waiting for ever.
        A finished task is dropped here, not left to its done-callback: that callback is queued for the event loop's next turn, and a loop that checks `running` before that turn never saw it empty (measured: it spun with the loop standing still, for as long as the machine was busy)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + limit
        while True:
            self.running -= {t for t in self.running if t.done()}
            if not self.running:
                return
            _, pending = await asyncio.wait(set(self.running), timeout=max(0.0, end - loop.time()))
            if pending:
                where = []
                for t in pending:
                    frames = [f"{f.f_code.co_filename.rsplit('/', 1)[-1]}:{f.f_lineno} {f.f_code.co_name}" for f in t.get_stack()]
                    where.append(f"{t.get_coro().__qualname__} at {frames[-1] if frames else '?'}")
                raise TimeoutError(f"still running after {limit} s: " + "; ".join(sorted(where)))
            await asyncio.sleep(0)  # let the done-callbacks run (they log a crashed task)
