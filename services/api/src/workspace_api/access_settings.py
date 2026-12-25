"""Organization access settings, stored in ``org_settings.access`` (ADR-0021)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class AccessSettings(BaseModel):
    """Organization-wide access rules, changed by organization admins."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: What a member of the organization may do in projects they were not added to.
    default_project_role: Literal["none", "viewer", "editor", "approver"] = "viewer"
    #: When on, nobody can confirm something they wrote or requested themselves.
    require_second_approver: bool = False
