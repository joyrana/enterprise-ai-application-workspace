"""Daily model usage per tenant, and the trace a run belongs to (ADR-0024).

Revision ID: 0012_usage
Revises: 0011_data_protection
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_usage"
down_revision = "0011_data_protection"
branch_labels = None
depends_on = None

CURRENT = "current_setting('app.tenant_id', true)"


def upgrade() -> None:
    op.create_table(
        "usage_daily",
        sa.Column("tenant_id", sa.String(64), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("runs", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_usd", sa.Numeric(14, 6), nullable=False, server_default=sa.text("0")),
    )
    rule = f"tenant_id = {CURRENT} OR {CURRENT} = '*'"
    op.execute("ALTER TABLE usage_daily ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE usage_daily FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON usage_daily USING ({rule}) WITH CHECK ({rule})")
    op.add_column("workflow_runs", sa.Column("trace_parent", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_runs", "trace_parent")
    op.drop_table("usage_daily")
