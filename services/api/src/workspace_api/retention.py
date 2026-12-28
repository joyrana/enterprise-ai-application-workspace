"""Removes data that is no longer needed (ADR-0022).

The run worker applies this every hour. It can also run on its own:

    python -m workspace_api.retention

- Projects deleted more than ``DELETED_PROJECT_DAYS`` ago (default 30) are removed for good.
- ``RETENTION_PROMPT_DAYS``: the request text and proposals of older finished runs are erased.
  Who ran what, when, and the tokens used stay. Off by default.
- ``RETENTION_AUDIT_DAYS``: older audit events are removed. Off by default.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from .auth import Principal
from .config import ConfigError, Settings
from .db import ALL_TENANTS, MAINTENANCE_LIMITS, AuditEvent, Database, Project, Workflow, WorkflowRun
from .logs import configure_logging
from .service import audit

log = logging.getLogger("workspace_api.retention")

_BATCH = 500


@dataclass(frozen=True)
class RetentionPolicy:
    deleted_project_days: int = 30
    prompt_days: int | None = None
    audit_days: int | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> RetentionPolicy:
        source = dict(os.environ if env is None else env)

        def days(name: str, default: int | None) -> int | None:
            raw = source.get(name, "").strip()
            if not raw:
                return default
            if not raw.isdigit() or not 1 <= int(raw) <= 36_500:
                raise ConfigError(f"{name} must be a number of days from 1 to 36500")
            return int(raw)

        return cls(
            deleted_project_days=days("DELETED_PROJECT_DAYS", 30) or 30,
            prompt_days=days("RETENTION_PROMPT_DAYS", None),
            audit_days=days("RETENTION_AUDIT_DAYS", None),
        )


def apply(session: Session, policy: RetentionPolicy) -> dict[str, int]:
    """Apply the policy once. Only one process does this at a time; others return at once."""
    if not session.scalar(select(func.pg_try_advisory_xact_lock(func.hashtext("workspace-retention")))):
        session.rollback()
        return {}
    now = datetime.now(UTC)
    done = {"projects": 0, "runs": 0, "workflows": 0, "audit_events": 0}

    purge = select(Project).where(Project.deleted_at < now - timedelta(days=policy.deleted_project_days)).limit(_BATCH)
    for project in session.scalars(purge.with_for_update(skip_locked=True)).all():
        principal = Principal(tenant_id=project.tenant_id, user_id="system", system=True)
        audit(session, principal, project.id, "project.purged", deleted_by=project.deleted_by)
        session.delete(project)
        done["projects"] += 1
    session.flush()

    if policy.prompt_days is not None:
        cutoff = now - timedelta(days=policy.prompt_days)
        for model, key, extra in (
            (WorkflowRun, "runs", {"result": None, "safety": None, "routing": None}),
            (Workflow, "workflows", {}),
        ):
            erased = session.execute(
                update(model)
                .where(model.finished_at < cutoff, model.redacted_at.is_(None))
                .values(input={"message": ""}, redacted_at=now, **extra)
                .execution_options(synchronize_session=False)
            )
            done[key] = erased.rowcount  # type: ignore[attr-defined]

    if policy.audit_days is not None:
        session.execute(text("SELECT set_config('app.retention', 'on', true)"))
        removed = session.execute(
            delete(AuditEvent)
            .where(AuditEvent.occurred_at < now - timedelta(days=policy.audit_days))
            .execution_options(synchronize_session=False)
        )
        done["audit_events"] = removed.rowcount  # type: ignore[attr-defined]
    session.commit()
    if any(done.values()):
        log.info("retention applied", extra=done)
    return done


def main() -> int:
    settings = Settings.from_env(serves_requests=False)
    configure_logging(settings.log_level)
    db = Database(settings.database_url, limits=MAINTENANCE_LIMITS)
    try:
        with db.new_session(ALL_TENANTS) as session:
            apply(session, RetentionPolicy.from_env())
    finally:
        db.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
