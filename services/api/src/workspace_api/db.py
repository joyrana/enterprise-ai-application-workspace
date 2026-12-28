"""Database models and session management (SQLAlchemy 2.0, PostgreSQL).

Tables:

* ``projects`` — one row per project, scoped by ``tenant_id``. Caches the
  project name from the latest spec and the current revision number.
* ``spec_revisions`` — immutable, append-only spec documents. A revision is
  never updated after insert; history is the audit trail of the spec.
* ``audit_events`` — append-only security- and change-relevant events.
* ``workflow_runs`` — skill executions (AI runs) and the proposals awaiting a decision.
* ``workflows`` — multi-step workflows; ``state`` is the checkpoint (ADR-0012).

Every query in the service layer filters on ``tenant_id``. Row-level security enforces the same
rule in PostgreSQL, so a forgotten filter returns nothing instead of another tenant's data.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import RunExecution


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(80))
    #: Set when deleted. The data is removed for good after a grace period (ADR-0022).
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[str | None] = mapped_column(String(128))

    __table_args__ = (
        Index("ix_projects_deleted", "deleted_at"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_projects_tenant_idempotency_key"),
        Index("ix_projects_tenant_created", "tenant_id", "created_at", "id"),
    )


class ProjectMember(Base):
    """A person's role in one project (ADR-0021). See ``access.py`` for what each role allows."""

    __tablename__ = "project_members"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    added_by: Mapped[str] = mapped_column(String(128), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("role IN ('viewer', 'editor', 'approver', 'admin')", name="ck_project_members_role"),
        Index("ix_project_members_tenant_user", "tenant_id", "user_id"),
    )


class SpecRevision(Base):
    __tablename__ = "spec_revisions"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    semantic_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    change_summary: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Not a foreign key: the trail outlives a deleted project (ADR-0022).
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_audit_tenant_project_id", "tenant_id", "project_id", "id"),
        Index("ix_audit_occurred", "occurred_at"),
    )


RUN_STATUSES = ("queued", "running", "succeeded", "failed")
WORKFLOW_STATUSES = ("running", "awaiting_review", "completed", "failed", "cancelled")
BUILD_STATUSES = (
    "queued",
    "running",
    "succeeded",
    "failed",
    "timed_out",
    "output_too_large",
    "rejected",
    "runner_error",
)
BUILD_ACTIVE = ("queued", "running")


class Workflow(Base):
    """A multi-step workflow. ``state`` is its checkpoint, written in the same transaction as each event."""

    __tablename__ = "workflows"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    definition_id: Mapped[str] = mapped_column(String(64), nullable=False)
    definition_version: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Set when retention erased the request text and proposals.
    redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(80))

    __table_args__ = (
        CheckConstraint(f"status IN {WORKFLOW_STATUSES!r}", name="ck_workflows_status"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_workflows_tenant_idempotency_key"),
        Index("ix_workflows_tenant_project_created", "tenant_id", "project_id", "created_at"),
    )


class WorkflowRun(Base):
    """One execution of a skill against a project. Holds proposals until a person decides on them.

    The description a person typed is stored in ``input`` (tenant-scoped project
    data). Model telemetry in ``model`` never contains prompt or completion text.
    """

    __tablename__ = "workflow_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    #: Null until routing has chosen a skill (or when no skill fits the request).
    skill_id: Mapped[str | None] = mapped_column(String(64))
    skill_version: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    routing: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    #: Deterministic injection scan of the message, plus proposals that echo flagged text.
    safety: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    base_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    model: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    decisions: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    applied_revision: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Set when retention erased the request text and proposals.
    redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String(80))
    #: Set when the run is a step of a multi-step workflow.
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workflows.id", ondelete="CASCADE")
    )
    workflow_step: Mapped[int | None] = mapped_column(Integer)
    #: W3C traceparent of the request that queued the run, so its execution joins that trace.
    trace_parent: Mapped[str | None] = mapped_column(String(64))
    #: Which worker holds the run, until when, and how many times it was started (ADR-0020).
    worker: Mapped[str | None] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES!r}", name="ck_workflow_runs_status"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_workflow_runs_tenant_idempotency_key"),
        Index("ix_workflow_runs_tenant_project_created", "tenant_id", "project_id", "created_at"),
        Index("ix_workflow_runs_tenant_status", "tenant_id", "status"),
        Index("ix_workflow_runs_workflow", "workflow_id"),
        Index("ix_workflow_runs_status_created", "status", "created_at"),
    )


class Build(Base):
    """A request to build a generated project in the isolated runner (ADR-0015).

    The API only records the request; a separate worker process claims it, runs the sandbox and
    stores the report (step results, log tail, artifact hashes). Built files are not stored.
    """

    __tablename__ = "builds"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    spec_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    generator: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    requested_by: Mapped[str] = mapped_column(String(128), nullable=False)
    worker: Mapped[str | None] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(f"status IN {BUILD_STATUSES!r}", name="ck_builds_status"),
        Index("ix_builds_tenant_project_created", "tenant_id", "project_id", "created_at"),
        Index("ix_builds_status_created", "status", "created_at"),
    )


class OrgSettings(Base):
    """Per-tenant organization settings: the policy set (ADR-0018), versioned for If-Match updates."""

    __tablename__ = "org_settings"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policies: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    policies_version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Organization brand themes (design_system.BrandTheme items), versioned separately.
    themes: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    themes_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    #: access.AccessSettings, versioned separately (ADR-0021).
    access: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    access_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    updated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


#: The newest migration this code was written for (tested against the migration history).
SCHEMA_REVISION = "0012_usage"

#: Matches every tenant's rows. Only for workers, retention and verification.
ALL_TENANTS = "*"


@dataclass(frozen=True)
class TimeLimits:
    """How long PostgreSQL works or waits for this process, so that one blocked table or a long
    query cannot use up every connection. Seconds."""

    statement: int = 15
    lock: int = 5
    idle_in_transaction: int = 60


#: Workers would rather wait than throw away the result of an AI run or a build.
WORKER_LIMITS = TimeLimits(statement=60, lock=30)
#: Upkeep reads and deletes in bulk.
MAINTENANCE_LIMITS = TimeLimits(statement=600, lock=30, idle_in_transaction=600)

_BEGIN = text(
    "SELECT set_config('app.tenant_id', :tenant, true), set_config('statement_timeout', :statement, true), "
    "set_config('lock_timeout', :lock, true), set_config('idle_in_transaction_session_timeout', :idle, true)"
)


def _begin(session: Session, _: object, connection: Connection) -> None:
    """Tell PostgreSQL the tenant and the time limits at the start of every transaction.

    ``SET LOCAL`` semantics, so this also works behind a connection pooler in transaction mode.
    """
    limits: TimeLimits = session.info["limits"]
    connection.execute(
        _BEGIN,
        {
            "tenant": session.info.get("tenant_id", ""),
            "statement": f"{limits.statement}s",
            "lock": f"{limits.lock}s",
            "idle": f"{limits.idle_in_transaction}s",
        },
    )


class UsageDaily(Base):
    """What a tenant's AI runs used on one day (UTC)."""

    __tablename__ = "usage_daily"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False, default=0, server_default=text("0"))


class Database:
    """Owns the engine and session factory for one application instance."""

    def __init__(
        self,
        url: str,
        *,
        run_execution: RunExecution = RunExecution.INLINE,
        daily_token_limit: int = 0,
        pool_size: int = 5,
        max_overflow: int = 5,
        limits: TimeLimits = TimeLimits(),  # noqa: B008 - immutable
    ) -> None:
        self.engine: Engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=pool_size,
            max_overflow=max_overflow,
            # Answer "busy" soon instead of letting requests pile up behind a full pool.
            pool_timeout=10,
            # Database errors are logged. Their text must not contain specifications or prompts.
            hide_parameters=True,
            # Notice a database that vanished without closing the connection (failover, network).
            connect_args={
                "connect_timeout": 5,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
                "tcp_user_timeout": 30_000,
            },
        )
        # Recovery differs by mode: only a deployment with workers may leave work queued.
        self._info = {"run_execution": run_execution, "daily_token_limit": daily_token_limit, "limits": limits}
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        event.listen(self._sessions, "after_begin", _begin)

    def new_session(self, tenant_id: str) -> Session:
        """A session that can only see and change ``tenant_id``'s rows (row-level security).

        Workers pass ``ALL_TENANTS`` to look for work. Close the session when done.
        """
        return self._sessions(info={"tenant_id": tenant_id, **self._info})

    def isolates_tenants(self) -> bool:
        """False when the database role ignores row-level security (superuser or BYPASSRLS)."""
        with self.engine.connect() as connection:
            query = "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
            return not connection.scalar(text(query))

    def schema_is_current(self) -> bool:
        """Whether migrations have run at least up to what this code needs.

        Newer is fine: during a rolling upgrade the old version keeps serving on the new schema.
        """
        with self.engine.connect() as connection:
            version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        return isinstance(version, str) and version[:4] >= SCHEMA_REVISION[:4]

    def dispose(self) -> None:
        self.engine.dispose()
