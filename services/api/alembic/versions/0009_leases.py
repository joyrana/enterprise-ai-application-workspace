"""Leases for AI runs and builds, so work survives a worker crash (ADR-0020).

Revision ID: 0009_leases
Revises: 0008_org_themes
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_leases"
down_revision = "0008_org_themes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("workflow_runs", "builds"):
        op.add_column(table, sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")))
        op.add_column(table, sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True))
        op.add_column(table, sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workflow_runs", sa.Column("worker", sa.String(128), nullable=True))
    # Workers look for queued work and expired leases across tenants.
    op.create_index("ix_workflow_runs_status_created", "workflow_runs", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_status_created", table_name="workflow_runs")
    op.drop_column("workflow_runs", "worker")
    for table in ("builds", "workflow_runs"):
        op.drop_column(table, "lease_expires_at")
        op.drop_column(table, "lease_token")
        op.drop_column(table, "attempts")
