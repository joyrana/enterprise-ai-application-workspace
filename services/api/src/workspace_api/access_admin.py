"""Managing project members and the organization's access settings (ADR-0021)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from org_policy import PolicySet

from . import service
from .access import Role
from .access_settings import AccessSettings
from .auth import USER_ID, Principal
from .db import OrgSettings, ProjectMember
from .errors import AppError, Forbidden, NotFound, PreconditionRequired, RevisionConflict

_VERSION_ETAG = re.compile(r'^"v(\d{1,9})"$')


class LastAdmin(AppError):
    status, code, title = 409, "last-project-admin", "A project needs at least one admin"


# --------------------------------------------------------------------------- members


def list_members(session: Session, principal: Principal, project_id: uuid.UUID) -> list[ProjectMember]:
    service.find_project(session, principal, project_id)
    return list(
        session.scalars(
            select(ProjectMember).where(ProjectMember.project_id == project_id).order_by(ProjectMember.user_id)
        )
    )


def _keep_an_admin(session: Session, project_id: uuid.UUID, user_id: str) -> None:
    others = session.scalar(
        select(func.count())
        .select_from(ProjectMember)
        .where(
            ProjectMember.project_id == project_id,
            ProjectMember.role == Role.ADMIN.value,
            ProjectMember.user_id != user_id,
        )
    )
    if not others:
        raise LastAdmin("Make someone else an admin first.")


def set_member(session: Session, principal: Principal, project_id: uuid.UUID, user_id: str, role: Role) -> None:
    # The project lock keeps two concurrent changes from removing the last two admins.
    project = service.find_project(session, principal, project_id, need=Role.ADMIN, lock=True)
    if not USER_ID.fullmatch(user_id):
        raise service.InvalidRequest("That is not a valid user id.")
    member = session.get(ProjectMember, (project_id, user_id))
    before = member.role if member is not None else None
    if before == Role.ADMIN.value and role is not Role.ADMIN:
        _keep_an_admin(session, project_id, user_id)
    if member is None:
        member = ProjectMember(
            project_id=project_id, user_id=user_id, tenant_id=project.tenant_id, added_by=principal.user_id
        )
        session.add(member)
    member.role = role.value
    if before != role.value:
        service.audit(
            session, principal, project_id, "project.member.set", user=user_id, role=role.value, previous=before
        )
    session.commit()


def remove_member(session: Session, principal: Principal, project_id: uuid.UUID, user_id: str) -> None:
    service.find_project(session, principal, project_id, need=Role.ADMIN, lock=True)
    member = session.get(ProjectMember, (project_id, user_id))
    if member is None:
        raise NotFound("No such member in this project.")
    if member.role == Role.ADMIN.value:
        _keep_an_admin(session, project_id, user_id)
    session.delete(member)
    service.audit(session, principal, project_id, "project.member.removed", user=user_id, previous=member.role)
    session.commit()


# --------------------------------------------------------------------------- organization settings


def put_settings(session: Session, principal: Principal, if_match: str | None, value: AccessSettings) -> int:
    if not principal.has_role("org-admin"):
        raise Forbidden("Only organization admins (role 'org-admin') can change access settings.")
    if if_match is None:
        raise PreconditionRequired('Send If-Match with the version you edited, e.g. If-Match: "v3".')
    match = _VERSION_ETAG.fullmatch(if_match.strip())
    if match is None:
        raise RevisionConflict('If-Match must be a version such as "v3".')
    row = session.scalar(select(OrgSettings).where(OrgSettings.tenant_id == principal.tenant_id).with_for_update())
    current = row.access_version if row is not None else 0
    if int(match.group(1)) != current:
        raise RevisionConflict(f"The access settings changed since you loaded them (now v{current}). Reload.")
    if row is None:
        row = OrgSettings(
            tenant_id=principal.tenant_id,
            policies=PolicySet().model_dump(mode="json"),
            policies_version=0,
            updated_by=principal.user_id,
        )
        session.add(row)
    row.access = value.model_dump(mode="json")
    row.access_version = current + 1
    row.updated_by = principal.user_id
    row.updated_at = datetime.now(UTC)
    service.audit(session, principal, None, "org.access.updated", version=current + 1, **row.access)
    session.commit()
    return current + 1
