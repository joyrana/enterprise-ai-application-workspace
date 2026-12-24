"""Isolated builds of generated projects (ADR-0015).

The API process only records build requests. A separate worker (``python -m
workspace_api.build_worker``) claims queued builds, generates the project archive, runs it
through ``build_runner`` (verification, then a locked-down container) and stores the report.
The API never starts a container or executes generated code.

Bounds: one active build per project and a few per tenant. A build whose worker crashed is
started again once its lease expires, and marked ``runner_error`` after repeated crashes.
"""

from __future__ import annotations

import json
import logging
import socket
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from build_runner import BuildReport, SandboxLimits, build_archive
from codegen_angular import toolchain as angular_toolchain
from codegen_react import toolchain as react_toolchain

from . import code, leases, metrics, service
from .access import Role
from .auth import Principal
from .db import ALL_TENANTS, BUILD_ACTIVE, Build, Database
from .errors import BuildAlreadyActive, BuildNotSupported, NotFound, TooManyBuilds
from .schemas import BuildOut, BuildPage, BuildReportOut

log = logging.getLogger("workspace_api.builds")

DEFAULT_LIMITS = SandboxLimits()
MAX_BUILD_ATTEMPTS = 2
MAX_ACTIVE_BUILDS_PER_TENANT = 5

#: Generator -> the dependencies the runner image has installed for its projects.
TOOLCHAINS = {"codegen-react": react_toolchain, "codegen-angular": angular_toolchain}

#: (archive path, output dir, toolchain, image, limits) -> report. Injected in tests.
Builder = Callable[[Path, Path, dict[str, Any], str, SandboxLimits], BuildReport]


def _default_builder(
    archive: Path, output: Path, tools: dict[str, Any], image: str, limits: SandboxLimits
) -> BuildReport:
    return build_archive(archive, output, tools, image=image, limits=limits)


def _out(build: Build) -> BuildOut:
    report = None
    if build.report:
        raw = build.report
        report = BuildReportOut(
            image=str(raw.get("image", "")),
            duration_ms=int(raw.get("duration_ms", 0)),
            exit_code=raw.get("exit_code"),
            reason=raw.get("reason"),
            steps=raw.get("steps", []),
            log_tail=raw.get("log_tail", []),
            artifacts=raw.get("artifacts", {}),
            isolation=raw.get("isolation", []),
        )
    return BuildOut(
        id=build.id,
        spec_revision=build.spec_revision,
        generator=build.generator,
        status=build.status,
        requested_by=build.requested_by,
        created_at=build.created_at,
        started_at=build.started_at,
        finished_at=build.finished_at,
        report=report,
    )


def request_build(session: Session, principal: Principal, project_id: uuid.UUID, revision: int | None) -> BuildOut:
    """Queue a build. Refused while generation is blocked or another build of the project is active."""
    project = service.find_project(session, principal, project_id, need=Role.EDITOR, lock=True)
    number, generated = code.project_at(session, principal, project_id, revision)
    active = session.scalar(
        select(func.count())
        .select_from(Build)
        .where(Build.tenant_id == principal.tenant_id, Build.project_id == project.id, Build.status.in_(BUILD_ACTIVE))
    )
    if active:
        raise BuildAlreadyActive("Wait for the current build to finish before starting another.")
    if generated.generator.split("@")[0] not in TOOLCHAINS:
        raise BuildNotSupported(f"The isolated runner cannot build {generated.generator} projects.")
    leases.lock_tenant(session, "builds", principal.tenant_id)
    tenant_active = session.scalar(
        select(func.count())
        .select_from(Build)
        .where(Build.tenant_id == principal.tenant_id, Build.status.in_(BUILD_ACTIVE))
    )
    if (tenant_active or 0) >= MAX_ACTIVE_BUILDS_PER_TENANT:
        raise TooManyBuilds(f"At most {MAX_ACTIVE_BUILDS_PER_TENANT} builds may be active at once. Try again shortly.")
    build = Build(
        tenant_id=principal.tenant_id,
        project_id=project.id,
        spec_revision=number,
        generator=generated.generator,
        status="queued",
        requested_by=principal.user_id,
    )
    session.add(build)
    session.flush()
    service.audit(session, principal, project.id, "build.requested", build_id=str(build.id), spec_revision=number)
    session.commit()
    session.refresh(build)
    return _out(build)


def list_builds(session: Session, principal: Principal, project_id: uuid.UUID) -> BuildPage:
    project = service.find_project(session, principal, project_id)
    rows = session.scalars(
        select(Build)
        .where(Build.tenant_id == principal.tenant_id, Build.project_id == project.id)
        .order_by(Build.created_at.desc(), Build.id)
        .limit(20)
    ).all()
    return BuildPage(items=[_out(b) for b in rows])


def get_build(session: Session, principal: Principal, project_id: uuid.UUID, build_id: uuid.UUID) -> BuildOut:
    project = service.find_project(session, principal, project_id)
    build = session.scalar(
        select(Build).where(
            Build.id == build_id, Build.tenant_id == principal.tenant_id, Build.project_id == project.id
        )
    )
    if build is None:
        raise NotFound("No such build in this project.")
    return _out(build)


# --------------------------------------------------------------------------- worker side


def recover_stale(session: Session) -> int:
    """Give up builds whose workers died repeatedly. Others are claimed again. Returns how many."""
    result = session.execute(
        update(Build)
        .where(leases.expired(Build), Build.attempts >= MAX_BUILD_ATTEMPTS)
        .values(
            status="runner_error",
            finished_at=func.now(),
            lease_token=None,
            lease_expires_at=None,
            report={"image": "", "duration_ms": 0, "exit_code": None, "reason": "the worker stopped responding"},
        )
        .returning(Build.id)
        .execution_options(synchronize_session=False)
    ).all()
    session.commit()
    return len(result)


def claim_next(session: Session, worker: str) -> leases.Claim | None:
    """Take the oldest build that is queued, or whose worker died and that has attempts left."""
    token = uuid.uuid4()
    waiting = (Build.status == "queued") | (leases.expired(Build) & (Build.attempts < MAX_BUILD_ATTEMPTS))
    candidate = (
        select(Build.id)
        .where(waiting)
        .order_by(Build.created_at, Build.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    claimed = session.execute(
        update(Build)
        .where(Build.id == candidate)
        .values(**leases.claim_values(Build, token, worker))
        .returning(Build.id)
        .execution_options(synchronize_session=False)
    ).scalar()
    session.commit()
    return leases.Claim(claimed, token) if claimed is not None else None


def process_one(
    db: Database,
    image: str,
    limits: SandboxLimits = DEFAULT_LIMITS,
    builder: Builder = _default_builder,
    worker: str | None = None,
) -> uuid.UUID | None:
    """Claim one build, run it in the isolated runner and store the report if the claim still holds."""
    session = db.new_session(ALL_TENANTS)
    try:
        recover_stale(session)
        claim = claim_next(session, worker or socket.gethostname())
        if claim is None:
            return None
        build = session.get(Build, claim.id)
        assert build is not None
        principal = Principal(tenant_id=build.tenant_id, user_id=build.requested_by, system=True)
        # From here on this session works for one tenant, like a request does.
        session.commit()
        session.info["tenant_id"] = build.tenant_id
        try:
            number, generated = code.project_at(session, principal, build.project_id, build.spec_revision)
            project = service.find_project(session, principal, build.project_id)
            filename, data = code.archive_bytes(project.name, number, generated)
            session.commit()  # release the connection: the build can run for minutes
            with (
                leases.heartbeat(db, Build, claim, max_s=limits.timeout_s + 60),
                tempfile.TemporaryDirectory(prefix="workspace-build-") as tmp,
            ):
                archive = Path(tmp) / filename
                archive.write_bytes(data)
                tools = TOOLCHAINS[generated.generator.split("@")[0]]()
                report = builder(archive, Path(tmp) / "dist", tools, image, limits)
            result: dict[str, Any] = json_report(report)
            status: str = report.status
        except SQLAlchemyError:
            raise  # not the build's fault: the lease expires and the build is tried again
        except Exception as exc:  # any other failure must end the build; it must never stay "running"
            log.exception("build failed in the worker", extra={"build_id": str(claim.id)})
            result = {
                "image": image,
                "duration_ms": 0,
                "exit_code": None,
                "reason": f"worker error: {type(exc).__name__}",
            }
            status = "runner_error"
        if not leases.still_held(session, Build, claim):
            session.rollback()
            metrics.LEASES_LOST.labels("build").inc()
            log.warning("lease lost, build result discarded", extra={"build_id": str(claim.id)})
            return claim.id
        build.status = status
        build.report = result
        build.finished_at = datetime.now(UTC)
        build.lease_token = build.lease_expires_at = None
        service.audit(session, principal, build.project_id, "build.finished", build_id=str(build.id), status=status)
        session.commit()
        metrics.BUILDS.labels(status).inc()
        metrics.BUILD_SECONDS.observe(int(result.get("duration_ms") or 0) / 1000)
        return build.id
    finally:
        session.close()


def json_report(report: BuildReport) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(report.to_json())
    return data
