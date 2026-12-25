"""Who may do what in a project (ADR-0021).

Roles build on each other:

- ``viewer`` reads the project;
- ``editor`` also changes the specification, starts AI runs and builds, and accepts proposals;
- ``approver`` also confirms facts and requirements;
- ``admin`` also manages the project's members.

A person's role is the strongest of their membership and the organization's default role. The
organization admin is admin everywhere. Someone with no role cannot tell the project exists.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from .access_settings import AccessSettings
from .auth import Principal
from .db import OrgSettings, Project, ProjectMember
from .errors import AppError, Forbidden, NotFound


class Role(StrEnum):
    VIEWER = "viewer"
    EDITOR = "editor"
    APPROVER = "approver"
    ADMIN = "admin"

    @property
    def rank(self) -> int:
        return list(Role).index(self)

    def allows(self, need: Role) -> bool:
        return self.rank >= need.rank


class SecondApproverRequired(AppError):
    status, code, title = 403, "second-approver-required", "Someone else must confirm this"


def settings_for(session: Session, tenant_id: str) -> tuple[int, AccessSettings]:
    row = session.execute(
        select(OrgSettings.access_version, OrgSettings.access).where(OrgSettings.tenant_id == tenant_id)
    ).one_or_none()
    return (0, AccessSettings()) if row is None else (row[0], AccessSettings.model_validate(row[1]))


def roles_for(session: Session, principal: Principal, project_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Role]:
    """The caller's role per project. Projects where they have none are left out."""
    ids = list(project_ids)
    if principal.system or principal.has_role("org-admin"):
        return dict.fromkeys(ids, Role.ADMIN)
    default = settings_for(session, principal.tenant_id)[1].default_project_role
    roles = {} if default == "none" else dict.fromkeys(ids, Role(default))
    members = session.execute(
        select(ProjectMember.project_id, ProjectMember.role).where(
            ProjectMember.project_id.in_(ids),
            ProjectMember.tenant_id == principal.tenant_id,
            ProjectMember.user_id == principal.user_id,
        )
    )
    for project_id, value in members:
        role = Role(value)
        if project_id not in roles or role.rank > roles[project_id].rank:
            roles[project_id] = role
    return roles


def role_in(session: Session, principal: Principal, project_id: uuid.UUID) -> Role | None:
    return roles_for(session, principal, [project_id]).get(project_id)


def require(role: Role | None, need: Role, project_id: uuid.UUID) -> Role:
    if role is None:
        raise NotFound(f"Project {project_id} was not found.")
    if not role.allows(need):
        raise Forbidden(f"This needs the project role '{need.value}'. Yours is '{role.value}'.")
    return role


def sees_all_projects(session: Session, principal: Principal) -> bool:
    if principal.system or principal.has_role("org-admin"):
        return True
    return settings_for(session, principal.tenant_id)[1].default_project_role != "none"


def add_creator(session: Session, principal: Principal, project: Project) -> None:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=principal.user_id,
            tenant_id=project.tenant_id,
            role=Role.ADMIN.value,
            added_by=principal.user_id,
        )
    )
