"""The loop shared by the run worker and the build worker: poll, back off on errors, stop cleanly."""

from __future__ import annotations

import logging
import random
import signal
import threading
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("workspace_api.worker")

MAX_BACKOFF_S = 30.0


def stop_on_signals() -> threading.Event:
    """An event set by SIGTERM or SIGINT, so an orchestrator can drain the worker."""
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    return stop


def poll(
    step: Callable[[], bool], stop: threading.Event, *, idle_s: float = 1.0, alive_file: Path | None = None
) -> None:
    """Call ``step`` until ``stop``. ``step`` returns True when it did work and more may be waiting.

    Errors (typically the database being away) are logged and retried with growing, jittered
    pauses instead of ending the process. ``alive_file`` is touched after each successful step,
    so a liveness probe can tell a stuck worker from an idle one.
    """
    failures = 0
    while not stop.is_set():
        try:
            busy = step()
        except Exception:
            failures += 1
            pause = min(MAX_BACKOFF_S, 2.0 ** min(failures, 5)) * (0.5 + random.random() / 2)  # noqa: S311 - jitter
            log.exception("worker step failed", extra={"failures": failures, "retry_in_s": round(pause, 1)})
            stop.wait(pause)
            continue
        failures = 0
        if alive_file is not None:
            alive_file.touch()
        if not busy:
            stop.wait(idle_s)
