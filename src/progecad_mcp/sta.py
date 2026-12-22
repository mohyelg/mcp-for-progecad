"""One single-threaded-apartment worker thread for every COM call.

progeCAD is an out-of-process STA server; COM proxies must be used from the
apartment that created them. All backend work is therefore submitted to this
one thread (same design as U-C4N/Autocad-MCP's ComBackend). The thread
initialises COM and registers the vendored IMessageFilter so that "retry
later" answers from a busy progeCAD are retried instead of failing.

A call that exceeds its timeout returns ``timeout`` to the client; the worker
thread is then considered poisoned (it may still be blocked inside progeCAD)
and is abandoned, and the next call starts a fresh worker. Proxies created
on the old thread are dropped (the backend rebinds lazily).
"""

from __future__ import annotations

import concurrent.futures as cf
import sys
import threading
from typing import Any, Callable

from . import message_filter
from .errors import CadError


class StaExecutor:
    def __init__(self, com_init: bool = True) -> None:
        self._com_init = com_init and sys.platform == "win32"
        self._lock = threading.Lock()
        self._pool: cf.ThreadPoolExecutor | None = None
        self.generation = 0
        self.filter_installed = False

    def _initializer(self) -> None:
        if self._com_init:
            import pythoncom

            pythoncom.CoInitialize()
            self.filter_installed = message_filter.install()

    def _ensure(self) -> cf.ThreadPoolExecutor:
        with self._lock:
            if self._pool is None:
                self.generation += 1
                self._pool = cf.ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix=f"progecad-sta-{self.generation}", initializer=self._initializer
                )
            return self._pool

    def run(self, fn: Callable[[], Any], timeout: float) -> Any:
        pool = self._ensure()
        fut = pool.submit(fn)
        try:
            return fut.result(timeout=timeout)
        except cf.TimeoutError:
            with self._lock:
                if self._pool is pool:
                    self._pool = None
            pool.shutdown(wait=False, cancel_futures=True)
            raise CadError("timeout", f"progeCAD did not answer within {timeout:.0f}s; the COM worker was reset.") from None

    def shutdown(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
