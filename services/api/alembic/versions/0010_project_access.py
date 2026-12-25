"""Project members and per-organization access settings (ADR-0021).

Revision ID: 0010_project_access
Revises: 0009_leases
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_project_access"
down_revision = "0009_leases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_members",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.String(128), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("added_by", sa.String(128), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("role IN ('viewer', 'editor', 'approver', 'admin')", name="ck_project_members_role"),
    )
    op.create_index("ix_project_members_tenant_user", "project_members", ["tenant_id", "user_id"])
    # Every existing project gets an owner, so none becomes unmanageable.
    op.execute(
        "INSERT INTO project_members (project_id, user_id, tenant_id, role, added_by) "
        "SELECT id, created_by, tenant_id, 'admin', created_by FROM projects"
    )
    op.add_column(
        "org_settings",
        sa.Column("access", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "org_settings", sa.Column("access_version", sa.Integer(), nullable=False, server_default=sa.text("0"))
    )


def downgrade() -> None:
    op.drop_column("org_settings", "access_version")
    op.drop_column("org_settings", "access")
    op.drop_index("ix_project_members_tenant_user", table_name="project_members")
    op.drop_table("project_members")
