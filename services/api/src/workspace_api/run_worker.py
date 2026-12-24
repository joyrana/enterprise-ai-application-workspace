"""Run worker: executes queued AI runs outside the API process (ADR-0020).

    python -m workspace_api.run_worker                  # 4 runs at a time
    python -m workspace_api.run_worker --concurrency 8
    python -m workspace_api.run_worker --once           # drain the queue, then exit

Needs the same ``MODEL_*`` settings as the API. Several workers may run at once. On SIGTERM a
worker takes no new runs and finishes the current ones; anything it cannot finish is picked up
by another worker when the lease expires.
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import threading
from pathlib import Path

from skill_sdk import SkillRegistry
from workspace_skills import default_registry

from . import runs
from .ai import ModelRuntime
from .config import RunExecution, Settings
from .db import Database
from .logs import configure_logging
from .worker_loop import poll, stop_on_signals

log = logging.getLogger("workspace_api.run_worker")

SWEEP_S = 15.0


def step(db: Database, worker: str, runtime: ModelRuntime, registry: SkillRegistry) -> bool:
    """Execute one run, if any is waiting."""
    with db.new_session() as session:
        claim = runs.claim_next(session, worker)
    if claim is None:
        return False
    runs.execute_claimed(db, claim, runtime, registry)
    return True


def sweep(db: Database, registry: SkillRegistry) -> bool:
    with db.new_session() as session:
        failed = runs.fail_abandoned(session, registry)
    if failed:
        log.warning("runs abandoned after repeated worker failures", extra={"count": failed})
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run-worker", description=__doc__)
    parser.add_argument("--once", action="store_true", help="drain the queue, then exit")
    parser.add_argument("--concurrency", type=int, default=int(os.environ.get("RUN_WORKER_CONCURRENCY", "4")))
    parser.add_argument("--poll", type=float, default=1.0, help="seconds between polls when idle")
    parser.add_argument("--alive-file", type=Path, default=None, help="touched while the worker is healthy")
    parser.add_argument("--drain", type=float, default=240.0, help="seconds to finish current runs on SIGTERM")
    args = parser.parse_args(argv)
    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")

    settings = Settings.from_env(serves_requests=False)
    configure_logging(settings.log_level)
    runtime = ModelRuntime.from_env()
    if runtime is None:
        log.error("no model is configured: set MODEL_PROFILE and MODEL_ID for the run worker")
        return 2
    registry = default_registry()
    # Each running slot uses a connection only while claiming, renewing or storing a result.
    db = Database(settings.database_url, run_execution=RunExecution.WORKER, pool_size=args.concurrency + 2)
    worker = f"{socket.gethostname()}:{os.getpid()}"
    try:
        if args.once:
            sweep(db, registry)
            while step(db, worker, runtime, registry):
                pass
            return 0
        stop = stop_on_signals()
        log.info("run worker started", extra={"worker": worker, "concurrency": args.concurrency})
        threads = [
            threading.Thread(
                target=poll,
                args=(lambda: step(db, worker, runtime, registry), stop),
                kwargs={"idle_s": args.poll},
                name=f"run-slot-{i}",
                daemon=True,
            )
            for i in range(args.concurrency)
        ]
        for thread in threads:
            thread.start()
        poll(lambda: sweep(db, registry), stop, idle_s=SWEEP_S, alive_file=args.alive_file)
        log.info("run worker draining", extra={"worker": worker})
        for thread in threads:
            thread.join(args.drain)
        return 0
    finally:
        db.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
