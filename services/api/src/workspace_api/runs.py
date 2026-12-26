"""AI runs: route a request to a skill, execute it in the background, apply decisions.

Lifecycle: ``queued`` → ``running`` → ``succeeded`` | ``failed``. Execution first
routes the request (ADR-0009): an explicit skill is used as-is; otherwise the
precondition filter runs, and the model chooses only when several skills apply.
A succeeded run holds proposals; applying the person's decisions creates at most
one new spec revision and can happen only once per run.

Execution happens in the run worker (``run_worker.py``), or, in inline mode, after the HTTP
response. Either way the run is held by a lease (``leases.py``): if its worker dies, another
worker starts it again, and after ``MAX_RUN_ATTEMPTS`` it is failed as ``interrupted``.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from appspec import ApplicationSpec, FactStatus, Provenance, Source
from model_gateway import Budget, ModelError, Usage, check_data_policy
from skill_sdk import (
    Decision,
    Outcome,
    RoutingError,
    SkillContext,
    SkillRegistry,
    SkillRouter,
    SpecCommand,
    apply_commands,
    flag_echoes,
    scan_spec,
    scan_text,
    unmet_preconditions,
)

from . import access, leases, metrics, service, telemetry, usage, workflows
from .access import Role, SecondApproverRequired
from .ai import ModelRuntime
from .auth import Principal
from .config import RunExecution
from .db import ALL_TENANTS, Database, Project, WorkflowRun
from .errors import (
    FieldError,
    IdempotencyConflict,
    ModelNotConfigured,
    ModelPolicyDenied,
    NotFound,
    RunAlreadyApplied,
    RunNotApplicable,
    SkillNotApplicable,
    SpecInvalid,
    TooManyRuns,
)
from .schemas import (
    ApplyRunRequest,
    ApplyRunResult,
    ModelUsage,
    RunCreate,
    RunError,
    RunModelInfo,
    RunOut,
    RunPage,
    RunRouting,
    RunSafety,
    SafetyScan,
    SkillInfo,
    SkillList,
)

log = logging.getLogger("workspace_api.runs")

MAX_ACTIVE_RUNS_PER_TENANT = 3
ROUTING_DEADLINE_S = 60.0
#: A run is started again after a worker crash, at most this many times in total.
MAX_RUN_ATTEMPTS = 3
#: Without workers, a run still queued after this long was lost in a restart.
INLINE_QUEUE_LIMIT = timedelta(minutes=5)
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_COMMANDS = TypeAdapter(list[SpecCommand])


class InvalidRequest(service.InvalidRequest):
    pass


def _classification(spec: ApplicationSpec) -> str | None:
    """The project's classification, or None while no person has set or confirmed one.

    A model's proposal does not count: accepting it must not open the door to a remote provider.
    """
    fact = spec.security.classification
    if fact.value is None:
        return None
    by_model = fact.provenance is not None and fact.provenance.source is Source.MODEL
    return None if by_model and fact.status is not FactStatus.CONFIRMED else fact.value.value


def _model_info(raw: dict[str, Any] | None) -> RunModelInfo | None:
    if not raw:
        return None
    used = raw.get("usage") or {}
    calls = raw.get("calls") or []
    return RunModelInfo(
        model_id=str(raw.get("model_id", "")),
        profile=str(raw.get("profile", "")),
        prompt_version=raw.get("prompt_version"),
        usage=ModelUsage(
            prompt_tokens=int(used.get("prompt_tokens", 0)),
            completion_tokens=int(used.get("completion_tokens", 0)),
            total_tokens=int(used.get("total_tokens", 0)),
        ),
        repaired=bool(raw.get("repaired", False)),
        calls=len(calls),
        latency_ms=round(sum(float(c.get("latency_ms", 0)) for c in calls), 1),
        estimated_cost_usd=raw.get("estimated_cost_usd"),
    )


def _routing_out(raw: dict[str, Any] | None) -> RunRouting | None:
    if not raw:
        return None
    model = raw.get("model") or {}
    return RunRouting(
        method=str(raw.get("method", "")),
        candidates=list(raw.get("candidates", [])),
        chosen=raw.get("skill_id"),
        confidence=raw.get("confidence"),
        rationale=str(raw.get("rationale", "")),
        model_id=model.get("model_id"),
        total_tokens=int((model.get("usage") or {}).get("total_tokens", 0)),
    )


def scan(text: str) -> SafetyScan:
    return SafetyScan.model_validate(scan_text(text).model_dump(mode="json"))


def _safety_out(raw: dict[str, Any] | None) -> RunSafety | None:
    if not raw:
        return None
    return RunSafety.model_validate({"flagged_proposals": [], **raw})


def _message(run: WorkflowRun) -> str:
    return str(run.input.get("message") or run.input.get("description") or "")


def _run_out(run: WorkflowRun) -> RunOut:
    result = run.result or {}
    return RunOut(
        id=run.id,
        skill_id=run.skill_id,
        skill_version=run.skill_version,
        status=run.status,
        message=_message(run),
        routing=_routing_out(run.routing),
        safety=_safety_out(run.safety),
        base_revision=run.base_revision,
        summary=result.get("summary"),
        not_applicable_reason=result.get("not_applicable_reason"),
        proposals=_COMMANDS.validate_python(result.get("proposals", [])),
        model=_model_info(run.model),
        error=RunError.model_validate(run.error) if run.error else None,
        applied_revision=run.applied_revision,
        decisions=run.decisions,
        workflow_id=run.workflow_id,
        workflow_step=run.workflow_step,
        redacted=run.redacted_at is not None,
        created_by=run.created_by,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def _run(
    session: Session, principal: Principal, project_id: uuid.UUID, run_id: uuid.UUID, *, lock: bool = False
) -> WorkflowRun:
    stmt = select(WorkflowRun).where(
        WorkflowRun.id == run_id, WorkflowRun.project_id == project_id, WorkflowRun.tenant_id == principal.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    run = session.scalars(stmt).one_or_none()
    if run is None:
        raise NotFound(f"Run {run_id} was not found.")
    return run


def _deadline_s(run: WorkflowRun, registry: SkillRegistry) -> float:
    """The longest a run may legitimately take: routing plus its skill (or the slowest skill)."""
    longest = max((m.timeout_s for m in registry.manifests()), default=180.0)
    if run.skill_id:
        try:
            return ROUTING_DEADLINE_S + registry.get(run.skill_id, run.skill_version).manifest.timeout_s
        except Exception:  # an old run of a skill version no longer registered
            return ROUTING_DEADLINE_S + longest
    return ROUTING_DEADLINE_S + longest


def fail_abandoned(session: Session, registry: SkillRegistry, *conditions: ColumnElement[bool]) -> int:
    """Fail runs nobody will finish, together with their workflow step. Commits; returns how many.

    With workers, a run whose worker died is started again, so only one that used up its
    attempts is abandoned. Without workers (inline execution), nothing would ever pick a run up
    again, so an expired or long-queued one is abandoned at once.
    """
    if session.info.get("run_execution") is RunExecution.WORKER:
        abandoned = leases.expired(WorkflowRun) & (WorkflowRun.attempts >= MAX_RUN_ATTEMPTS)
    else:
        too_old = datetime.now(UTC) - INLINE_QUEUE_LIMIT
        abandoned = leases.expired(WorkflowRun) | (
            (WorkflowRun.status == "queued") & (WorkflowRun.created_at < too_old)
        )
    rows = session.scalars(
        select(WorkflowRun).where(abandoned, *conditions).with_for_update(skip_locked=True).limit(100)
    ).all()
    for run in rows:
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.lease_token = run.lease_expires_at = None
        run.error = {"kind": "interrupted", "message": "The run did not finish. Start a new run to try again."}
        principal = Principal(tenant_id=run.tenant_id, user_id=run.created_by, system=True)
        service.audit(session, principal, run.project_id, "ai.run.failed", run_id=str(run.id), error_kind="interrupted")
        session.flush()
        if run.workflow_id:
            try:
                with session.begin_nested():
                    workflows.on_run_finished(session, run, None, registry)
            except OperationalError:
                raise
            except Exception:
                # One broken workflow must not keep every other abandoned run, of every tenant,
                # from being cleaned up. Reading the workflow brings its state up to date.
                log.exception("workflow not updated", extra={"run_id": str(run.id)})
    session.commit()
    return len(rows)


def expire_if_stale(session: Session, run: WorkflowRun, registry: SkillRegistry) -> None:
    if run.status in ("queued", "running") and fail_abandoned(session, registry, WorkflowRun.id == run.id):
        session.refresh(run)


# --------------------------------------------------------------------------- skills


def list_skills(session: Session, principal: Principal, project_id: uuid.UUID, registry: SkillRegistry) -> SkillList:
    project = service.find_project(session, principal, project_id)
    spec = service.current_spec(session, project)
    items = []
    for m in registry.manifests():
        missing = unmet_preconditions(m, spec)
        items.append(
            SkillInfo(
                id=m.id,
                name=m.name,
                description=m.description,
                category=m.category.value,
                version=m.version,
                applicable=not missing,
                unmet_preconditions=missing,
                message_required="message" in m.required_inputs,
            )
        )
    return SkillList(items=items)


# --------------------------------------------------------------------------- create


def check_active_limit(session: Session, principal: Principal) -> None:
    """Refuse a new run at the tenant's limit. Holds a tenant lock until the caller commits its insert."""
    leases.lock_tenant(session, "runs", principal.tenant_id)
    active = session.scalar(
        select(func.count())
        .select_from(WorkflowRun)
        .where(WorkflowRun.tenant_id == principal.tenant_id, WorkflowRun.status.in_(("queued", "running")))
    )
    if (active or 0) >= MAX_ACTIVE_RUNS_PER_TENANT:
        raise TooManyRuns(f"At most {MAX_ACTIVE_RUNS_PER_TENANT} AI runs may be active at once. Try again shortly.")


def data_policy_problem(runtime: ModelRuntime, spec: ApplicationSpec) -> str | None:
    """Why this project's data may not go to the configured model, or None."""
    try:
        check_data_policy(
            runtime.capabilities, _classification(spec), allow_remote=runtime.allow_remote_for_confidential
        )
    except ModelError as exc:
        return exc.detail
    return None


def new_run(
    session: Session,
    principal: Principal,
    project: Project,
    *,
    message: str,
    skill_id: str | None,
    skill_version: str | None,
    model_label: str,
    idempotency_key: str | None = None,
    idempotency_fingerprint: str | None = None,
    workflow_id: uuid.UUID | None = None,
    workflow_step: int | None = None,
) -> WorkflowRun:
    """Insert a queued run (screened for prompt injection) and audit it. The caller commits and executes."""
    report = scan_text(message)
    # Text accepted earlier is part of later prompts, so it is screened too (indirect injection).
    spec_signals = scan_spec(service.current_spec(session, project))
    run = WorkflowRun(
        id=uuid.uuid4(),
        tenant_id=principal.tenant_id,
        project_id=project.id,
        skill_id=skill_id,
        skill_version=skill_version,
        status="queued",
        input={"message": message},
        safety=report.model_dump(mode="json")
        | {"flagged_proposals": [], "spec_signals": [s.model_dump(mode="json") for s in spec_signals]},
        base_revision=project.current_revision,
        created_by=principal.user_id,
        idempotency_key=idempotency_key,
        idempotency_fingerprint=idempotency_fingerprint,
        workflow_id=workflow_id,
        workflow_step=workflow_step,
        trace_parent=telemetry.current_trace_parent(),
    )
    session.add(run)
    service.audit(
        session,
        principal,
        project.id,
        "ai.run.started",
        run_id=str(run.id),
        skill=f"{skill_id}@{skill_version}" if skill_id else "auto",
        model=model_label,
        message_chars=len(message),
        injection_risk=report.risk,
        injection_signals=sorted({s.kind.value for s in report.signals}),
        spec_injection_paths=[s.path for s in spec_signals][:10],
        workflow_id=str(workflow_id) if workflow_id else None,
    )
    return run


def create_run(
    session: Session,
    principal: Principal,
    project_id: uuid.UUID,
    body: RunCreate,
    idempotency_key: str | None,
    runtime: ModelRuntime | None,
    registry: SkillRegistry,
) -> tuple[RunOut, bool]:
    """Create a queued run. Returns (run, created). The caller schedules execution when created."""
    fail_abandoned(session, registry, WorkflowRun.tenant_id == principal.tenant_id)
    project = service.find_project(session, principal, project_id, need=Role.EDITOR)
    fingerprint = None
    if idempotency_key is not None:
        if not IDEMPOTENCY_KEY.fullmatch(idempotency_key):
            raise InvalidRequest("Idempotency-Key must be 8-128 characters of [A-Za-z0-9._:-].")
        fingerprint = "sha256:" + hashlib.sha256(f"{project_id}:{body.model_dump_json()}".encode()).hexdigest()
        existing = session.scalars(
            select(WorkflowRun).where(
                WorkflowRun.tenant_id == principal.tenant_id, WorkflowRun.idempotency_key == idempotency_key
            )
        ).one_or_none()
        if existing is not None:
            if existing.idempotency_fingerprint != fingerprint:
                raise IdempotencyConflict("This Idempotency-Key was already used with a different request.")
            return _run_out(existing), False

    spec = service.current_spec(session, project)
    skill_version = None
    if body.skill_id is not None:
        try:
            skill_version = SkillRouter(registry).check_explicit(body.skill_id, spec).version
        except RoutingError as exc:
            raise SkillNotApplicable(str(exc)) from exc

    if runtime is None:
        raise ModelNotConfigured(
            "Set MODEL_PROFILE and MODEL_ID (see .env.example and docs/adr/0007-model-providers.md)."
        )
    problem = data_policy_problem(runtime, spec)
    if problem is not None:
        raise ModelPolicyDenied(problem)

    usage.check_limit(session, principal)
    check_active_limit(session, principal)
    run = new_run(
        session,
        principal,
        project,
        message=body.message,
        skill_id=body.skill_id,
        skill_version=skill_version,
        model_label=runtime.label,
        idempotency_key=idempotency_key,
        idempotency_fingerprint=fingerprint,
    )
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise IdempotencyConflict("A concurrent request used the same Idempotency-Key.") from None
    session.refresh(run)
    return _run_out(run), True


# --------------------------------------------------------------------------- execute


def _failed_model_info(runtime: ModelRuntime, prompt_version: str | None, exc: ModelError) -> dict[str, Any]:
    """What a failed run still spent: its calls were made and billed even though it has no result."""
    used = sum((c.usage for c in exc.calls), Usage())
    return {
        "model_id": runtime.model_id,
        "profile": runtime.profile,
        "prompt_version": prompt_version,
        "usage": used.model_dump() | {"total_tokens": used.total_tokens},
        "repaired": False,
        "estimated_cost_usd": runtime.prices.cost(used) if runtime.prices else None,
        "calls": [c.model_dump() for c in exc.calls],
    }


def _record_usage(session: Session, run: WorkflowRun) -> None:
    """Count the run's tokens, for routing and for the skill, toward the tenant's day."""
    parts = [run.model or {}, (run.routing or {}).get("model") or {}]
    tokens = sum(int((p.get("usage") or {}).get("total_tokens", 0)) for p in parts)
    usage.record(session, run.tenant_id, tokens=tokens, cost_usd=(run.model or {}).get("estimated_cost_usd"))


def _claim(session: Session, worker: str, *conditions: ColumnElement[bool]) -> leases.Claim | None:
    token = uuid.uuid4()
    candidate = (
        select(WorkflowRun.id)
        .where(*conditions)
        .order_by(WorkflowRun.created_at, WorkflowRun.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    claimed = session.execute(
        update(WorkflowRun)
        .where(WorkflowRun.id == candidate)
        .values(**leases.claim_values(WorkflowRun, token, worker))
        .returning(WorkflowRun.id)
        .execution_options(synchronize_session=False)
    ).scalar()
    session.commit()
    return leases.Claim(claimed, token) if claimed is not None else None


def claim_next(session: Session, worker: str) -> leases.Claim | None:
    """Take the oldest run that is queued, or whose worker died and that has attempts left."""
    waiting = WorkflowRun.status == "queued"
    orphaned = leases.expired(WorkflowRun) & (WorkflowRun.attempts < MAX_RUN_ATTEMPTS)
    return _claim(session, worker, waiting | orphaned)


def execute_run(db: Database, run_id: uuid.UUID, runtime: ModelRuntime, registry: SkillRegistry) -> None:
    """Execute a queued run inside the API process (inline mode), and any workflow step it unlocks."""
    pending = [run_id]
    while pending:
        with db.new_session(ALL_TENANTS) as session:
            claim = _claim(session, "inline", WorkflowRun.id == pending.pop(0), WorkflowRun.status == "queued")
        if claim is not None:
            pending.extend(execute_claimed(db, claim, runtime, registry))


def execute_claimed(
    db: Database, claim: leases.Claim, runtime: ModelRuntime, registry: SkillRegistry
) -> list[uuid.UUID]:
    """Route and run a claimed request, and store the result if the claim still holds.

    When the run is a workflow step, the workflow checkpoint is updated in the same transaction.
    Returns the queued runs of steps that can start next.
    """
    session = db.new_session(ALL_TENANTS)
    try:
        run = session.get(WorkflowRun, claim.id)
        assert run is not None
        run_id = run.id
        principal = Principal(tenant_id=run.tenant_id, user_id=run.created_by, system=True)
        # From here on this session works for one tenant, like a request does.
        session.commit()
        session.info["tenant_id"] = run.tenant_id
        try:
            project = service.find_project(session, principal, run.project_id)
        except NotFound:
            return []  # deleted since the claim; deleting already ended this run
        spec = service.spec_at(session, project, run.base_revision)
        message = _message(run)
        # Everything the skill needs is loaded. End the transaction so the pooled connection is
        # free while the model works: a call can take minutes, and the pool is small.
        session.commit()

        status = "failed"
        result: dict[str, Any] | None = None
        model: dict[str, Any] | None = None
        error: dict[str, Any] | None = None
        prompt_version: str | None = None
        cleanup = ExitStack()
        span = cleanup.enter_context(telemetry.run_span(run.trace_parent))
        span.set_attribute("workspace.run_id", str(run_id))
        started = time.perf_counter()
        metrics.RUN_WAIT_SECONDS.observe(max(0.0, (datetime.now(UTC) - run.created_at).total_seconds()))
        cleanup.enter_context(leases.heartbeat(db, WorkflowRun, claim, max_s=_deadline_s(run, registry) + 30))
        try:
            check_data_policy(
                runtime.capabilities, _classification(spec), allow_remote=runtime.allow_remote_for_confidential
            )
            provider = runtime.provider()
            # The run's own HTTP connections are released when it ends, however it ends.
            cleanup.callback(getattr(provider, "close", lambda: None))
            decision = SkillRouter(registry).route(
                message,
                spec,
                provider=provider,
                budget=Budget(max_calls=2, max_total_tokens=8_000, deadline_s=ROUTING_DEADLINE_S),
                explicit=run.skill_id,
                call_timeout_s=min(runtime.call_timeout_s, ROUTING_DEADLINE_S),
                prices=runtime.prices,
            )
            run.routing = decision.model_dump(mode="json")
            if decision.skill_id is None:
                status = "succeeded"
                result = {
                    "summary": "No skill fits this request.",
                    "not_applicable_reason": decision.rationale,
                    "proposals": [],
                }
            else:
                skill = registry.get(decision.skill_id)
                manifest = skill.manifest
                prompt_version = manifest.prompt_version
                run.skill_id, run.skill_version = manifest.id, manifest.version
                context = SkillContext(
                    spec=spec,
                    provider=provider,
                    budget=Budget(
                        max_calls=max(1, manifest.max_model_calls),
                        max_total_tokens=max(1, manifest.max_total_tokens),
                        deadline_s=manifest.timeout_s,
                    ),
                    prices=runtime.prices,
                    call_timeout_s=runtime.call_timeout_s,
                )
                output = skill.run(context, dict(run.input))
                status = "succeeded"
                result = {
                    "summary": output.summary,
                    "not_applicable_reason": output.not_applicable_reason,
                    "proposals": [p.model_dump(mode="json") for p in output.proposals],
                }
                model = output.model
                suspicious = [message, *(s.text for s in scan_spec(spec))]
                flags = [f for text in suspicious for f in flag_echoes(text, scan_text(text), output.proposals)]
                if run.safety and flags:
                    flags = list({f.proposal_id: f for f in reversed(flags)}.values())
                    run.safety = run.safety | {"flagged_proposals": [f.model_dump() for f in flags]}
        except ModelError as exc:
            error = {"kind": exc.kind.value, "message": exc.user_message}
            model = _failed_model_info(runtime, prompt_version, exc)
            log.warning("ai run failed", extra={"run_id": str(run_id), "kind": exc.kind.value, "detail": exc.detail})
        except (ValueError, RoutingError) as exc:
            error = {"kind": "invalid_input", "message": str(exc)[:300]}
        except Exception:
            log.exception("ai run crashed", extra={"run_id": str(run_id)})
            error = {"kind": "internal", "message": "The run failed unexpectedly. Quote the run id when reporting it."}
        finally:
            cleanup.close()

        with session.no_autoflush:
            if not leases.still_held(session, WorkflowRun, claim):
                # Another worker took over, or the run was given up. Its outcome stands.
                session.rollback()
                metrics.LEASES_LOST.labels("ai_run").inc()
                log.warning("lease lost, result discarded", extra={"run_id": str(run_id)})
                return []
        run.lease_token = run.lease_expires_at = None
        run.status = status
        run.result = result
        run.model = model
        run.error = error
        run.finished_at = datetime.now(UTC)
        service.audit(
            session,
            principal,
            project.id,
            "ai.run.succeeded" if status == "succeeded" else "ai.run.failed",
            run_id=str(run_id),
            skill=run.skill_id,
            routing=(run.routing or {}).get("method"),
            proposals=len(result["proposals"]) if result else 0,
            flagged_proposals=len((run.safety or {}).get("flagged_proposals", [])),
            error_kind=error["kind"] if error else None,
        )
        _record_usage(session, run)
        next_runs = workflows.on_run_finished(session, run, runtime, registry) if run.workflow_id else []
        session.commit()
        skill_label = run.skill_id or "none"
        metrics.RUNS.labels(skill_label, status, error["kind"] if error else "").inc()
        metrics.RUN_SECONDS.labels(skill_label).observe(time.perf_counter() - started)
        return next_runs
    finally:
        session.close()


# --------------------------------------------------------------------------- read


def get_run(
    session: Session, principal: Principal, project_id: uuid.UUID, run_id: uuid.UUID, registry: SkillRegistry
) -> RunOut:
    service.find_project(session, principal, project_id)
    run = _run(session, principal, project_id, run_id)
    expire_if_stale(session, run, registry)
    return _run_out(run)


def list_runs(session: Session, principal: Principal, project_id: uuid.UUID, registry: SkillRegistry) -> RunPage:
    service.find_project(session, principal, project_id)
    rows = list(
        session.scalars(
            select(WorkflowRun)
            .where(WorkflowRun.tenant_id == principal.tenant_id, WorkflowRun.project_id == project_id)
            .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
            .limit(20)
        )
    )
    for run in rows:
        expire_if_stale(session, run, registry)
    return RunPage(items=[_run_out(r) for r in rows])


# --------------------------------------------------------------------------- apply


def apply_run(
    session: Session,
    principal: Principal,
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    if_match: str | None,
    body: ApplyRunRequest,
    runtime: ModelRuntime | None = None,
    registry: SkillRegistry | None = None,
) -> tuple[ApplyRunResult, list[uuid.UUID]]:
    """Apply decisions. Returns the result and any workflow step runs to execute next."""
    project = service.lock_project_at_revision(session, principal, project_id, if_match)
    run = _run(session, principal, project_id, run_id, lock=True)
    if run.applied_revision is not None or run.decisions is not None:
        raise RunAlreadyApplied("Start a new run to propose further changes.")
    if run.status != "succeeded" or not run.skill_id or not (run.result or {}).get("proposals"):
        raise RunNotApplicable(f"Run status is '{run.status}' and it has no proposals.")

    commands = _COMMANDS.validate_python(run.result["proposals"] if run.result else [])
    known = {c.proposal_id for c in commands}
    decisions: dict[str, Decision] = {}
    errors = []
    for i, item in enumerate(body.decisions):
        if item.proposal_id not in known:
            errors.append(FieldError(path=f"/decisions/{i}/proposal_id", message="unknown proposal id"))
        elif item.proposal_id in decisions:
            errors.append(FieldError(path=f"/decisions/{i}/proposal_id", message="duplicate decision"))
        else:
            decisions[item.proposal_id] = item.decision
    if errors:
        raise SpecInvalid("Some decisions do not match this run's proposals.", errors=errors)
    if Decision.CONFIRM in decisions.values():
        access.require(access.role_in(session, principal, project_id), Role.APPROVER, project_id)
        second = access.settings_for(session, principal.tenant_id)[1].require_second_approver
        if second and run.created_by == principal.user_id:
            raise SecondApproverRequired(
                "You requested these proposals. Accept them, and have another approver confirm them."
            )

    model = run.model or {}
    provenance = Provenance(
        source=Source.MODEL,
        skill_id=run.skill_id,
        skill_version=run.skill_version,
        model_id=f"{model.get('profile', 'unknown')}:{model.get('model_id', 'unknown')}"[:200],
        prompt_version=model.get("prompt_version"),
    )
    spec = service.current_spec(session, project)
    updated, results = apply_commands(spec, commands, decisions, provenance=provenance, actor=principal.user_id)
    applied = sum(1 for r in results if r.outcome is Outcome.APPLIED)
    confirmed = sum(
        1 for r in results if r.outcome is Outcome.APPLIED and decisions.get(r.proposal_id) is Decision.CONFIRM
    )
    summary = body.change_summary or f"Applied {applied} AI proposal(s) from {run.skill_id}"
    outcome = service.write_revision(
        session,
        principal,
        project,
        updated,
        summary,
        audit_action="ai.proposals.applied",
        audit_details={"run_id": str(run.id), "applied": applied, "confirmed": confirmed, "decided": len(decisions)},
    )
    flagged = {f["proposal_id"] for f in (run.safety or {}).get("flagged_proposals", [])}
    accepted_flagged = sum(1 for r in results if r.outcome is Outcome.APPLIED and r.proposal_id in flagged)
    if accepted_flagged:
        service.audit(
            session,
            principal,
            project.id,
            "ai.flagged_proposals.accepted",
            run_id=str(run.id),
            count=accepted_flagged,
            proposal_ids=sorted(
                r.proposal_id for r in results if r.outcome is Outcome.APPLIED and r.proposal_id in flagged
            ),
        )
    run.decisions = {pid: d.value for pid, d in decisions.items()}
    run.applied_revision = outcome.revision.revision if outcome.created else None
    next_runs: list[uuid.UUID] = []
    if run.workflow_id and registry is not None:
        next_runs = workflows.on_run_applied(session, principal, run, runtime, registry)
    session.commit()
    session.refresh(run)
    result = ApplyRunResult(
        run=_run_out(run), results=results, revision=outcome.revision, revision_created=outcome.created
    )
    return result, next_runs
