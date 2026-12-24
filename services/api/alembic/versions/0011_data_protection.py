"""Row-level security, append-only audit trail, recoverable deletion and retention (ADR-0022).

Revision ID: 0011_data_protection
Revises: 0010_project_access
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_data_protection"
down_revision = "0010_project_access"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "projects",
    "project_members",
    "audit_events",
    "workflow_runs",
    "workflows",
    "builds",
    "org_settings",
)
# Unset means NULL, which matches nothing: a session that forgot its tenant sees no rows.
# '*' is set only by workers that look for work across tenants, and by migrations.
CURRENT = "current_setting('app.tenant_id', true)"


def upgrade() -> None:
    for table in TENANT_TABLES:
        rule = f"tenant_id = {CURRENT} OR {CURRENT} = '*'"
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # FORCE: the policy also binds the table owner, so one database role is enough.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({rule}) WITH CHECK ({rule})")
    # spec_revisions has no tenant column; it follows its project, whose own policy applies here.
    rule = "EXISTS (SELECT 1 FROM projects p WHERE p.id = spec_revisions.project_id)"
    op.execute("ALTER TABLE spec_revisions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE spec_revisions FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON spec_revisions USING ({rule}) WITH CHECK ({rule})")

    # The audit trail outlives its project and cannot be edited. Only retention may delete rows.
    op.drop_constraint("audit_events_project_id_fkey", "audit_events", type_="foreignkey")
    op.execute(
        """
        CREATE FUNCTION audit_events_append_only() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'DELETE' AND current_setting('app.retention', true) = 'on' THEN
            RETURN OLD;
          END IF;
          RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        "CREATE TRIGGER audit_events_append_only BEFORE UPDATE OR DELETE ON audit_events "
        "FOR EACH ROW EXECUTE FUNCTION audit_events_append_only();"
    )
    op.create_index("ix_audit_occurred", "audit_events", ["occurred_at"])

    op.add_column("projects", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("projects", sa.Column("deleted_by", sa.String(128), nullable=True))
    op.create_index("ix_projects_deleted", "projects", ["deleted_at"])
    op.add_column("workflow_runs", sa.Column("redacted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workflows", sa.Column("redacted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("workflows", "redacted_at")
    op.drop_column("workflow_runs", "redacted_at")
    op.drop_index("ix_projects_deleted", table_name="projects")
    op.drop_column("projects", "deleted_by")
    op.drop_column("projects", "deleted_at")
    op.drop_index("ix_audit_occurred", table_name="audit_events")
    op.execute("DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS audit_events_append_only()")
    # Events of projects that are gone cannot satisfy the old foreign key.
    op.execute("UPDATE audit_events SET project_id = NULL WHERE project_id NOT IN (SELECT id FROM projects)")
    op.create_foreign_key(
        "audit_events_project_id_fkey", "audit_events", "projects", ["project_id"], ["id"], ondelete="CASCADE"
    )
    for table in ("spec_revisions", *reversed(TENANT_TABLES)):
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
