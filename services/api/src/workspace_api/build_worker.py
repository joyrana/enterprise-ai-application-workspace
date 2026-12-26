"""Build worker: claims queued builds and runs them in the isolated runner (ADR-0015).

Run it as its own process on a host with a container runtime and the runner image, never
inside the API process:

    uv run python -m workspace_api.build_worker            # poll every 2 s
    uv run python -m workspace_api.build_worker --once     # process at most one build

The worker needs database access and Docker; it needs no model credentials.
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
from pathlib import Path

from build_runner import SandboxLimits

from . import builds
from .config import Environment, Settings
from .db import WORKER_LIMITS, Database
from .logs import configure_logging
from .telemetry import serve_metrics
from .worker_loop import poll, stop_on_signals

log = logging.getLogger("workspace_api.build_worker")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build-worker", description=__doc__)
    parser.add_argument("--once", action="store_true", help="process at most one queued build, then exit")
    parser.add_argument("--poll", type=float, default=2.0, help="seconds between polls when idle")
    parser.add_argument("--image", default=os.environ.get("BUILD_RUNNER_IMAGE", "workspace-build-runner:local"))
    parser.add_argument("--runtime", default=os.environ.get("BUILD_RUNNER_RUNTIME", ""), help="e.g. runsc (gVisor)")
    parser.add_argument("--timeout", type=float, default=300.0, help="per-build wall-clock limit in seconds")
    parser.add_argument("--alive-file", type=Path, default=None, help="touched while the worker is healthy")
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 840:
        parser.error("--timeout must be between 1 and 840 seconds (the image ends any build after 900)")
    settings = Settings.from_env(serves_requests=False)
    configure_logging(settings.log_level)

    db = Database(settings.database_url, limits=WORKER_LIMITS)
    limits = SandboxLimits(timeout_s=args.timeout, runtime=args.runtime)
    if settings.environment is Environment.PRODUCTION and not args.runtime:
        log.warning("builds share the host kernel; set BUILD_RUNNER_RUNTIME=runsc to isolate them with gVisor")
    serve_metrics()
    worker = f"{socket.gethostname()}:{os.getpid()}"

    def step() -> bool:
        build_id = builds.process_one(db, args.image, limits, worker=worker)
        if build_id is not None:
            log.info("build finished", extra={"build_id": str(build_id)})
        return build_id is not None

    try:
        if args.once:
            step()
            return 0
        # On SIGTERM the current build finishes (it is bounded by --timeout), then the worker exits.
        poll(step, stop_on_signals(), idle_s=args.poll, alive_file=args.alive_file)
        return 0
    finally:
        db.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
