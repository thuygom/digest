"""Heavy work in a fresh process per request, and a recycle guard for the server process.

A report run keeps hundreds of MB in the long-lived server after it returns (2026-11-18: 35 MB idle ->
391 MB after one report -> 539 MB after two). Each heavy request therefore runs in its own spawned
process that exits when it is done, which hands all of its memory back.

The guard is the fallback: when the container's memory (cgroup, children included) passes
DIGEST_RECYCLE_BYTES (default 3 GiB) and no request is in flight, the server exits and Docker's
restart policy starts a clean one. Work in progress is never cut.

    DIGEST_ISOLATE        1 (default) runs heavy requests in child processes; 0 runs them in the server
    DIGEST_WORKERS        heavy requests running at once (default 4); more wait for a free slot
    DIGEST_RECYCLE_BYTES  recycle threshold in bytes (default 3 GiB); 0 turns the guard off
"""
from __future__ import annotations

import importlib
import logging
import multiprocessing
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path

_LOG = logging.getLogger(__name__)
_LOCK = threading.Lock()
_POOL: ProcessPoolExecutor | None = None
_IN_FLIGHT = 0
DEFAULT_RECYCLE_BYTES = 3 * 1024 ** 3
CGROUP_MEMORY = Path("/sys/fs/cgroup/memory.current")


class ChildError(Exception):
    """A failure inside the child that is not a DigestError (the server answers 503)."""


def enabled() -> bool:
    return os.getenv("DIGEST_ISOLATE", "1") != "0"


def _child_init():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _child_call(target: str, payload: dict):
    """Runs in the child. Returns plain values only, so nothing custom has to cross the process boundary."""
    from .report import DigestError
    module, name = target.rsplit(":", 1)
    try:
        return ("ok", getattr(importlib.import_module(module), name)(payload))
    except DigestError as exc:
        return ("digest_error", exc.code, str(exc), exc.status)
    except Exception as exc:
        logging.getLogger(__name__).error("Isolated call failed (%s)", type(exc).__name__)
        return ("error", type(exc).__name__)


def _pool() -> ProcessPoolExecutor:
    global _POOL
    with _LOCK:
        if _POOL is None:
            workers = max(1, int(os.getenv("DIGEST_WORKERS", "4")))
            # spawn + one task per child: every heavy request starts clean and its memory leaves with it.
            _POOL = ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                                        max_tasks_per_child=1, initializer=_child_init)
        return _POOL


@contextmanager
def in_flight():
    """Marks a request as running so the recycle guard waits for it."""
    global _IN_FLIGHT
    with _LOCK:
        _IN_FLIGHT += 1
    try:
        yield
    finally:
        with _LOCK:
            _IN_FLIGHT -= 1


def running() -> int:
    with _LOCK:
        return _IN_FLIGHT


def call(target: str, payload: dict, *, local=None):
    """target is 'module:function'. Raises DigestError as the function would; other failures as ChildError.
    With isolation off the call stays in this process (`local` when given, so callers' names still apply)."""
    if not enabled():
        if local is not None:
            return local(payload)
        module, name = target.rsplit(":", 1)
        return getattr(importlib.import_module(module), name)(payload)
    from .report import DigestError
    result = _pool().submit(_child_call, target, payload).result()
    if result[0] == "ok":
        return result[1]
    if result[0] == "digest_error":
        raise DigestError(result[1], result[2], result[3])
    raise ChildError(result[1])


def memory_bytes() -> int | None:
    try:
        return int(CGROUP_MEMORY.read_text().strip())
    except (OSError, ValueError):
        return None


def should_recycle(used: int | None, limit: int, busy: int) -> bool:
    return bool(limit) and used is not None and used > limit and busy == 0


def start_recycle_guard(stop_server, *, interval: float = 15.0, exit=os._exit):
    """Background thread: past the threshold with nothing in flight, stop serving and exit for a clean restart."""
    limit = int(os.getenv("DIGEST_RECYCLE_BYTES", str(DEFAULT_RECYCLE_BYTES)))
    if not limit:
        return None

    def watch():
        while True:
            time.sleep(interval)
            used = memory_bytes()
            if should_recycle(used, limit, running()):
                _LOG.warning("Recycling: container memory %d MB over %d MB with no request in flight",
                             used // 2 ** 20, limit // 2 ** 20)
                try:
                    stop_server()
                finally:
                    exit(0)
                return

    thread = threading.Thread(target=watch, name="digest-recycle-guard", daemon=True)
    thread.start()
    return thread
