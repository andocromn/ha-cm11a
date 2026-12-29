"""An event loop whose clock jumps ahead instead of waiting."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import selectors


class _Selector(selectors.DefaultSelector):
    now = 0.0

    def select(self, timeout: float | None = None):
        ready = super().select(0)
        if not ready:
            if timeout is None:
                raise RuntimeError("Nothing left to wait for: this would hang forever")
            self.now += timeout
        return ready


def run[T](coroutine: Coroutine[object, object, T]) -> T:
    """Run a coroutine in virtual time. Every run has the same timing."""
    selector = _Selector()
    loop = asyncio.SelectorEventLoop(selector)
    loop.time = lambda: selector.now  # type: ignore[method-assign]
    loop._clock_resolution = 1e-6  # type: ignore[attr-defined]
    try:
        return loop.run_until_complete(coroutine)
    finally:
        for task in asyncio.all_tasks(loop):
            task.cancel()
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
