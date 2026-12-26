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
import time
from pathlib import Path

from skill_sdk import SkillRegistry
from workspace_skills import default_registry

from . import retention, runs
from .ai import ModelRuntime
from .config import RunExecution, Settings
from .db import ALL_TENANTS, MAINTENANCE_LIMITS, WORKER_LIMITS, Database
from .logs import configure_logging
from .telemetry import configure_tracing, serve_metrics
from .worker_loop import poll, stop_on_signals

log = logging.getLogger("workspace_api.run_worker")

SWEEP_S = 15.0
RETENTION_S = 3600.0


def step(db: Database, worker: str, runtime: ModelRuntime, registry: SkillRegistry) -> bool:
    """Execute one run, if any is waiting."""
    with db.new_session(ALL_TENANTS) as session:
        claim = runs.claim_next(session, worker)
    if claim is None:
        return False
    runs.execute_claimed(db, claim, runtime, registry)
    return True


class Sweeper:
    """Regular upkeep: abandoned runs every time, retention every hour."""

    def __init__(self, db: Database, registry: SkillRegistry, policy: retention.RetentionPolicy) -> None:
        self._db, self._registry, self._policy = db, registry, policy
        self._retention_due = 0.0

    def __call__(self) -> bool:
        sweep(self._db, self._registry)
        if time.monotonic() >= self._retention_due:
            self._retention_due = time.monotonic() + RETENTION_S
            with self._db.new_session(ALL_TENANTS) as session:
                session.info["limits"] = MAINTENANCE_LIMITS
                retention.apply(session, self._policy)
        return False


def sweep(db: Database, registry: SkillRegistry) -> bool:
    with db.new_session(ALL_TENANTS) as session:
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
    policy = retention.RetentionPolicy.from_env()
    registry = default_registry()
    # Each running slot uses a connection only while claiming, renewing or storing a result.
    db = Database(
        settings.database_url,
        run_execution=RunExecution.WORKER,
        daily_token_limit=settings.daily_token_limit,
        pool_size=args.concurrency + 2,
        limits=WORKER_LIMITS,
    )
    configure_tracing("workspace-run-worker")
    serve_metrics()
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
        poll(Sweeper(db, registry, policy), stop, idle_s=SWEEP_S, alive_file=args.alive_file)
        log.info("run worker draining", extra={"worker": worker})
        # One deadline for all slots together: it has to fit the orchestrator's grace period.
        deadline = time.monotonic() + args.drain
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return 0
    finally:
        db.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
