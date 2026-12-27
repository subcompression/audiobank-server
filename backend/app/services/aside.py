"""Run heavy functions in a process of their own.

Hundreds of large web pages are read for the concert search. In a separate process they neither slow down
the app nor take it along should one of them bring the process down.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import threading
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Any

PROCESSES = 2


def _end_with_parent() -> None:
    parent = multiprocessing.parent_process()

    def watch() -> None:
        parent.join()
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


class Aside:
    def __init__(self) -> None:
        self._pool: ProcessPoolExecutor | None = None

    async def run(self, fn: Callable, *args: Any) -> Any:
        """fn must be a module-level function. A crash is tried once more, then raised as BrokenProcessPool."""
        for last in (False, True):
            if self._pool is None:
                self._pool = ProcessPoolExecutor(PROCESSES, multiprocessing.get_context("spawn"), _end_with_parent)
            pool = self._pool
            try:
                return await asyncio.get_running_loop().run_in_executor(pool, fn, *args)
            except BrokenProcessPool:
                if self._pool is pool:  # others that were waiting may have replaced it already
                    self._pool = None
                if last:
                    raise

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False)
            self._pool = None
