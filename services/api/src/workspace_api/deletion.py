"""Deleting a project, and undoing it (ADR-0022).

Deleting hides the project at once and stops its work. The data is removed for good after a
grace period (``retention.py``); until then an organization admin can restore it. The audit
trail is kept either way.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import service
from .access import Role
from .auth import Principal
from .db import BUILD_ACTIVE, Build, Project, WorkflowRun
from .errors import Forbidden, NotFound


def delete_project(session: Session, principal: Principal, project_id: uuid.UUID, confirm_name: str) -> None:
    project = service.find_project(session, principal, project_id, need=Role.ADMIN, lock=True)
    if confirm_name.strip() != project.name:
        raise service.InvalidRequest("confirm_name must be the project's exact name.")
    project.deleted_at = datetime.now(UTC)
    project.deleted_by = principal.user_id
    # Clearing the lease also makes any worker still on it discard its result.
    stopped = {"finished_at": datetime.now(UTC), "lease_token": None, "lease_expires_at": None}
    session.execute(
        update(WorkflowRun)
        .where(WorkflowRun.project_id == project.id, WorkflowRun.status.in_(("queued", "running")))
        .values(status="failed", error={"kind": "interrupted", "message": "The project was deleted."}, **stopped)
    )
    session.execute(
        update(Build)
        .where(Build.project_id == project.id, Build.status.in_(BUILD_ACTIVE))
        .values(status="runner_error", report={"reason": "the project was deleted"}, **stopped)
    )
    service.audit(session, principal, project.id, "project.deleted", name=project.name)
    session.commit()


def _require_org_admin(principal: Principal) -> None:
    if not principal.has_role("org-admin"):
        raise Forbidden("Only organization admins (role 'org-admin') can do this.")


def list_deleted(session: Session, principal: Principal) -> list[Project]:
    _require_org_admin(principal)
    return list(
        session.scalars(
            select(Project)
            .where(Project.tenant_id == principal.tenant_id, Project.deleted_at.is_not(None))
            .order_by(Project.deleted_at.desc())
            .limit(100)
        )
    )


def restore(session: Session, principal: Principal, project_id: uuid.UUID) -> None:
    _require_org_admin(principal)
    project = session.scalar(
        select(Project)
        .where(Project.id == project_id, Project.tenant_id == principal.tenant_id, Project.deleted_at.is_not(None))
        .with_for_update()
    )
    if project is None:
        raise NotFound("No such deleted project. It may have been removed for good.")
    project.deleted_at = project.deleted_by = None
    service.audit(session, principal, project.id, "project.restored", name=project.name)
    session.commit()
