"""HTTP routes for API v1. Handlers stay thin: parse, authorize, delegate to ``service``."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.orm import Session

from appspec import ApplicationSpec, json_schema
from design_system import DesignSystemContract
from skill_sdk import SkillRegistry

from . import (
    access,
    access_admin,
    builds,
    code,
    deletion,
    impact,
    org,
    runs,
    service,
    themes,
    ui,
    upgrade,
    usage,
    workflows,
)
from .access import Role
from .ai import ModelRuntime
from .auth import CurrentPrincipal, Principal
from .config import Environment, RunExecution, Settings
from .errors import Problem
from .schemas import (
    MAX_REVISION,
    AiStatus,
    ApplyRunRequest,
    ApplyRunResult,
    AuditPage,
    AuthConfig,
    BuildOut,
    BuildPage,
    CodeDiff,
    CodeFile,
    CodeManifest,
    DeletedProject,
    DeletedProjectList,
    DesignSystemList,
    Health,
    ImpactReport,
    Me,
    MemberList,
    MemberOut,
    MemberUpdate,
    OrgAccessOut,
    OrgAccessUpdate,
    OrgPolicyOut,
    OrgPolicyUpdate,
    OrgThemesOut,
    OrgThemesUpdate,
    PolicyReport,
    ProjectCreate,
    ProjectOut,
    ProjectPage,
    RunCreate,
    RunOut,
    RunPage,
    SafetyScan,
    SafetyScanRequest,
    SkillList,
    SpecRevisionOut,
    SpecRevisionPage,
    SpecUpdate,
    SpecValidationResult,
    UiPreview,
    UpgradeResult,
    UsageDay,
    UsageOut,
    WorkflowCreate,
    WorkflowDefinitionList,
    WorkflowOut,
    WorkflowPage,
)

log = logging.getLogger("workspace_api.routes")


def get_session(request: Request, principal: CurrentPrincipal) -> Iterator[Session]:
    """A session confined to the caller's tenant by the database itself."""
    with request.app.state.db.new_session(principal.tenant_id) as session:
        yield session


def get_probe_session(request: Request) -> Iterator[Session]:
    """A session that sees no tenant's rows, for health checks."""
    with request.app.state.db.new_session("") as session:
        yield session


DbSession = Annotated[Session, Depends(get_session)]
ProbeSession = Annotated[Session, Depends(get_probe_session)]
ProjectId = Annotated[uuid.UUID, Path(description="Project identifier.")]
Limit = Annotated[int, Query(ge=1, le=100, description="Page size.")]
Cursor = Annotated[str | None, Query(max_length=512, description="Opaque cursor from a previous page.")]

_PROBLEM = {"model": Problem, "content": {"application/problem+json": {}}}
COMMON_ERRORS: dict[int | str, dict[str, Any]] = {
    400: _PROBLEM,
    401: _PROBLEM,
    403: _PROBLEM,
    404: _PROBLEM,
    413: _PROBLEM,
    422: _PROBLEM,
}

api = APIRouter(prefix="/api/v1", responses=COMMON_ERRORS)
ops = APIRouter(tags=["operations"])


# --------------------------------------------------------------------------- operations


@ops.get("/healthz", response_model=Health, summary="Liveness")
def healthz() -> Health:
    return Health(status="ok")


@ops.get(
    "/readyz", response_model=Health, summary="Readiness (database reachable and migrated)", responses={503: _PROBLEM}
)
def readyz(request: Request, session: ProbeSession, response: Response) -> Health:
    try:
        session.execute(text("SELECT 1"))
        if not request.app.state.db.schema_is_current():
            log.error("the database schema is older than this version; run the migrations")
            raise RuntimeError("migrations have not run")
        settings: Settings = request.app.state.settings
        if settings.environment is Environment.PRODUCTION and not request.app.state.db.isolates_tenants():
            log.error("the database role ignores row-level security; use a role without SUPERUSER or BYPASSRLS")
            raise RuntimeError("tenant isolation is off")
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="unavailable")
    return Health(status="ok")


# --------------------------------------------------------------------------- projects


@api.post(
    "/projects",
    response_model=ProjectOut,
    status_code=status.HTTP_201_CREATED,
    tags=["projects"],
    summary="Create a project with an initial, empty specification (revision 1)",
    responses={
        200: {"model": ProjectOut, "description": "Replay of an earlier request with the same Idempotency-Key."},
        409: _PROBLEM,
    },
)
def create_project(
    body: ProjectCreate,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ProjectOut:
    result = service.create_project(session, principal, body, idempotency_key)
    if not result.created:
        response.status_code = status.HTTP_200_OK
    response.headers["Location"] = f"/api/v1/projects/{result.project.id}"
    return result.project


@api.get("/projects", response_model=ProjectPage, tags=["projects"], summary="List projects, newest first")
def list_projects(
    principal: CurrentPrincipal, session: DbSession, limit: Limit = 20, cursor: Cursor = None
) -> ProjectPage:
    return service.list_projects(session, principal, limit, cursor)


@api.get("/projects/{project_id}", response_model=ProjectOut, tags=["projects"], summary="Get a project")
def get_project(project_id: ProjectId, principal: CurrentPrincipal, session: DbSession) -> ProjectOut:
    return service.get_project(session, principal, project_id)


# --------------------------------------------------------------------------- specification


@api.get(
    "/projects/{project_id}/spec",
    response_model=SpecRevisionOut,
    tags=["specification"],
    summary="Get the current specification; the ETag identifies its revision",
)
def get_spec(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, response: Response
) -> SpecRevisionOut:
    out = service.get_spec(session, principal, project_id)
    response.headers["ETag"] = service.etag(out.revision)
    return out


@api.put(
    "/projects/{project_id}/spec",
    response_model=SpecRevisionOut,
    tags=["specification"],
    summary="Save a new specification revision (optimistic concurrency via If-Match)",
    responses={412: _PROBLEM, 428: _PROBLEM},
)
def put_spec(
    project_id: ProjectId,
    body: SpecUpdate,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> SpecRevisionOut:
    result = service.update_spec(session, principal, project_id, if_match, body)
    response.headers["ETag"] = service.etag(result.revision.revision)
    response.headers["X-Revision-Created"] = "true" if result.created else "false"
    return result.revision


@api.post(
    "/projects/{project_id}/spec/validate",
    response_model=SpecValidationResult,
    tags=["specification"],
    summary="Validate a candidate specification without saving it",
)
def validate_spec(
    project_id: ProjectId, body: ApplicationSpec, principal: CurrentPrincipal, session: DbSession
) -> SpecValidationResult:
    return service.validate_candidate(session, principal, project_id, body)


@api.post(
    "/projects/{project_id}/impact",
    response_model=ImpactReport,
    tags=["specification"],
    summary="Preview what a candidate specification would change in the screens and generated code",
    description="Nothing is saved. Compares the candidate with the current revision.",
)
def preview_impact(
    project_id: ProjectId, body: ApplicationSpec, principal: CurrentPrincipal, session: DbSession
) -> ImpactReport:
    return impact.preview(session, principal, project_id, body)


@api.get(
    "/projects/{project_id}/spec/revisions",
    response_model=SpecRevisionPage,
    tags=["specification"],
    summary="List specification revisions, newest first",
)
def list_revisions(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, limit: Limit = 20, cursor: Cursor = None
) -> SpecRevisionPage:
    return service.list_revisions(session, principal, project_id, limit, cursor)


@api.get(
    "/projects/{project_id}/spec/revisions/{revision}",
    response_model=SpecRevisionOut,
    tags=["specification"],
    summary="Get a specific specification revision",
)
def get_revision(
    project_id: ProjectId,
    revision: Annotated[int, Path(ge=1, le=MAX_REVISION)],
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
) -> SpecRevisionOut:
    out = service.get_spec(session, principal, project_id, revision)
    response.headers["ETag"] = service.etag(out.revision)
    return out


@api.get("/projects/{project_id}/audit", response_model=AuditPage, tags=["audit"], summary="Project audit trail")
def list_audit(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, limit: Limit = 50, cursor: Cursor = None
) -> AuditPage:
    return service.list_audit(session, principal, project_id, limit, cursor)


# --------------------------------------------------------------------------- schemas


@api.get("/schemas/application-spec", tags=["schemas"], summary="JSON Schema of the current specification version")
def application_spec_schema() -> dict[str, Any]:
    return json_schema()


# --------------------------------------------------------------------------- AI


def _runtime(request: Request) -> ModelRuntime | None:
    runtime = request.app.state.model_runtime
    return runtime if isinstance(runtime, ModelRuntime) else None


def _registry(request: Request) -> SkillRegistry:
    registry = request.app.state.skill_registry
    assert isinstance(registry, SkillRegistry)
    return registry


RunId = Annotated[uuid.UUID, Path(description="Run identifier.")]


@api.get("/ai/status", response_model=AiStatus, tags=["ai"], summary="Which model (if any) is configured")
def ai_status(request: Request, principal: CurrentPrincipal) -> AiStatus:
    runtime = _runtime(request)
    if runtime is None:
        return AiStatus(configured=False, model=None, profile=None, remote=None, structured_mode=None)
    return AiStatus(
        configured=True,
        model=runtime.label,
        profile=runtime.profile,
        remote=runtime.capabilities.remote,
        structured_mode=runtime.capabilities.structured_mode.value,
        circuit=runtime.breaker.state if runtime.breaker is not None else None,
    )


@api.post(
    "/safety/scan",
    response_model=SafetyScan,
    tags=["ai"],
    summary="Screen request text for prompt-injection signals before starting a run (deterministic, no model)",
)
def scan_text(body: SafetyScanRequest, principal: CurrentPrincipal) -> SafetyScan:
    return runs.scan(body.text)


@api.get(
    "/projects/{project_id}/skills",
    response_model=SkillList,
    tags=["ai"],
    summary="Skills and whether each can run on this project now",
)
def list_project_skills(
    project_id: ProjectId, request: Request, principal: CurrentPrincipal, session: DbSession
) -> SkillList:
    return runs.list_skills(session, principal, project_id, _registry(request))


@api.post(
    "/projects/{project_id}/runs",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["ai"],
    summary="Start an AI run: route the message to a skill (or use skill_id) and poll for proposals",
    responses={
        200: {"model": RunOut, "description": "Replay of an earlier request with the same Idempotency-Key."},
        403: _PROBLEM,
        409: _PROBLEM,
        429: _PROBLEM,
        503: _PROBLEM,
    },
)
def start_run(
    project_id: ProjectId,
    body: RunCreate,
    request: Request,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    background: BackgroundTasks,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RunOut:
    runtime = _runtime(request)
    registry = _registry(request)
    run, created = runs.create_run(session, principal, project_id, body, idempotency_key, runtime, registry)
    response.headers["Location"] = f"/api/v1/projects/{project_id}/runs/{run.id}"
    if created and runtime is not None and _inline(request):
        # Background tasks run before request dependencies are torn down, so give the request's
        # connection back now instead of holding it for the whole run.
        session.close()
        background.add_task(runs.execute_run, request.app.state.db, run.id, runtime, registry)
    if not created:
        response.status_code = status.HTTP_200_OK
    return run


@api.get(
    "/projects/{project_id}/runs",
    response_model=RunPage,
    tags=["ai"],
    summary="Recent AI runs, newest first (resume after a page refresh)",
)
def list_project_runs(
    project_id: ProjectId, request: Request, principal: CurrentPrincipal, session: DbSession
) -> RunPage:
    return runs.list_runs(session, principal, project_id, _registry(request))


@api.get(
    "/projects/{project_id}/runs/{run_id}",
    response_model=RunOut,
    tags=["ai"],
    summary="Get an AI run, its routing decision and proposals",
)
def get_project_run(
    project_id: ProjectId, run_id: RunId, request: Request, principal: CurrentPrincipal, session: DbSession
) -> RunOut:
    return runs.get_run(session, principal, project_id, run_id, _registry(request))


@api.post(
    "/projects/{project_id}/runs/{run_id}/apply",
    response_model=ApplyRunResult,
    tags=["ai"],
    summary="Apply per-proposal decisions (accept, confirm, reject) as one new revision",
    responses={409: _PROBLEM, 412: _PROBLEM, 428: _PROBLEM},
)
def apply_project_run(
    project_id: ProjectId,
    run_id: RunId,
    body: ApplyRunRequest,
    request: Request,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    background: BackgroundTasks,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ApplyRunResult:
    runtime = _runtime(request)
    registry = _registry(request)
    result, next_runs = runs.apply_run(session, principal, project_id, run_id, if_match, body, runtime, registry)
    _schedule(request, session, background, next_runs, runtime, registry)
    response.headers["ETag"] = service.etag(result.revision.revision)
    return result


def _inline(request: Request) -> bool:
    settings: Settings = request.app.state.settings
    return settings.run_execution is RunExecution.INLINE


def _schedule(
    request: Request,
    session: Session,
    background: BackgroundTasks,
    run_ids: list[uuid.UUID],
    runtime: ModelRuntime | None,
    registry: SkillRegistry,
) -> None:
    """Execute newly queued runs here in inline mode; otherwise a worker picks them up."""
    if runtime is None or not run_ids or not _inline(request):
        return
    session.close()  # see start_run: do not hold the request's connection during the run
    for run_id in run_ids:
        background.add_task(runs.execute_run, request.app.state.db, run_id, runtime, registry)


# --------------------------------------------------------------------------- workflows

WorkflowId = Annotated[uuid.UUID, Path(description="Workflow identifier.")]


@api.get(
    "/workflow-definitions",
    response_model=WorkflowDefinitionList,
    tags=["workflows"],
    summary="Built-in multi-step workflows",
)
def list_workflow_definitions(principal: CurrentPrincipal) -> WorkflowDefinitionList:
    return workflows.list_definitions()


@api.post(
    "/projects/{project_id}/workflows",
    response_model=WorkflowOut,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["workflows"],
    summary="Start a multi-step workflow; it pauses for review after each step that proposes changes",
    responses={
        200: {"model": WorkflowOut, "description": "Replay of an earlier request with the same Idempotency-Key."},
        403: _PROBLEM,
        409: _PROBLEM,
        429: _PROBLEM,
        503: _PROBLEM,
    },
)
def start_project_workflow(
    project_id: ProjectId,
    body: WorkflowCreate,
    request: Request,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    background: BackgroundTasks,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> WorkflowOut:
    runtime = _runtime(request)
    registry = _registry(request)
    wf, created, next_runs = workflows.start_workflow(
        session, principal, project_id, body, idempotency_key, runtime, registry
    )
    response.headers["Location"] = f"/api/v1/projects/{project_id}/workflows/{wf.id}"
    if not created:
        response.status_code = status.HTTP_200_OK
    _schedule(request, session, background, next_runs, runtime, registry)
    return wf


@api.get(
    "/projects/{project_id}/workflows",
    response_model=WorkflowPage,
    tags=["workflows"],
    summary="Recent workflows, newest first",
)
def list_project_workflows(
    project_id: ProjectId, request: Request, principal: CurrentPrincipal, session: DbSession
) -> WorkflowPage:
    return workflows.list_workflows(session, principal, project_id, _registry(request))


@api.get(
    "/projects/{project_id}/workflows/{workflow_id}",
    response_model=WorkflowOut,
    tags=["workflows"],
    summary="One workflow with its step checkpoint",
)
def get_project_workflow(
    project_id: ProjectId, workflow_id: WorkflowId, request: Request, principal: CurrentPrincipal, session: DbSession
) -> WorkflowOut:
    return workflows.get_workflow(session, principal, project_id, workflow_id, _registry(request))


@api.post(
    "/projects/{project_id}/workflows/{workflow_id}/resume",
    response_model=WorkflowOut,
    tags=["workflows"],
    summary="Retry a failed step (bounded) or restart a stalled one",
    responses={409: _PROBLEM, 503: _PROBLEM},
)
def resume_project_workflow(
    project_id: ProjectId,
    workflow_id: WorkflowId,
    request: Request,
    principal: CurrentPrincipal,
    session: DbSession,
    background: BackgroundTasks,
) -> WorkflowOut:
    runtime = _runtime(request)
    registry = _registry(request)
    wf, next_runs = workflows.resume_workflow(session, principal, project_id, workflow_id, runtime, registry)
    _schedule(request, session, background, next_runs, runtime, registry)
    return wf


@api.post(
    "/projects/{project_id}/workflows/{workflow_id}/cancel",
    response_model=WorkflowOut,
    tags=["workflows"],
    summary="Cancel a workflow; a step run already in progress finishes but nothing further starts",
    responses={409: _PROBLEM},
)
def cancel_project_workflow(
    project_id: ProjectId, workflow_id: WorkflowId, principal: CurrentPrincipal, session: DbSession
) -> WorkflowOut:
    return workflows.cancel_workflow(session, principal, project_id, workflow_id)


# --------------------------------------------------------------------------- design systems and UI preview


@api.get(
    "/design-systems",
    response_model=DesignSystemList,
    tags=["design"],
    summary="Built-in design-system contracts",
)
def list_design_systems(principal: CurrentPrincipal, session: DbSession) -> DesignSystemList:
    return ui.list_design_systems(themes.themes_for(session, principal.tenant_id))


@api.get(
    "/design-systems/{design_system_id}",
    response_model=DesignSystemContract,
    tags=["design"],
    summary="One design-system contract: component mappings, tokens and rules",
)
def get_design_system(
    design_system_id: Annotated[str, Path(max_length=64)], principal: CurrentPrincipal
) -> DesignSystemContract:
    return ui.get_design_system(design_system_id)


@api.get(
    "/projects/{project_id}/ui",
    response_model=UiPreview,
    tags=["design"],
    summary="UI IR derived from a spec revision, its issues, and its rendering with the project's design system",
)
def get_project_ui(
    project_id: ProjectId,
    principal: CurrentPrincipal,
    session: DbSession,
    revision: Annotated[
        int | None, Query(ge=1, le=MAX_REVISION, description="Spec revision; defaults to the current one.")
    ] = None,
) -> UiPreview:
    return ui.preview(session, principal, project_id, revision)


# --------------------------------------------------------------------------- generated code

Revision = Annotated[
    int | None, Query(ge=1, le=MAX_REVISION, description="Spec revision; defaults to the current one.")
]


@api.get(
    "/projects/{project_id}/code",
    response_model=CodeManifest,
    tags=["code"],
    summary="Generated React + Fluent 2 project for a spec revision: file list, hashes and warnings",
)
def get_project_code(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, revision: Revision = None
) -> CodeManifest:
    return code.manifest(session, principal, project_id, revision)


@api.get(
    "/projects/{project_id}/code/file",
    response_model=CodeFile,
    tags=["code"],
    summary="One generated file",
)
def get_project_code_file(
    project_id: ProjectId,
    principal: CurrentPrincipal,
    session: DbSession,
    path: Annotated[str, Query(min_length=1, max_length=200)],
    revision: Revision = None,
) -> CodeFile:
    return code.file(session, principal, project_id, path, revision)


@api.get(
    "/projects/{project_id}/code/diff",
    response_model=CodeDiff,
    tags=["code"],
    summary="Unified diff of the generated code between two spec revisions",
)
def get_project_code_diff(
    project_id: ProjectId,
    principal: CurrentPrincipal,
    session: DbSession,
    base: Annotated[int, Query(ge=1, le=MAX_REVISION, alias="from", description="Older spec revision.")],
    head: Annotated[
        int | None, Query(ge=1, le=MAX_REVISION, alias="to", description="Newer revision; defaults to current.")
    ] = None,
) -> CodeDiff:
    return code.diff(session, principal, project_id, base, head)


@api.get(
    "/projects/{project_id}/code.zip",
    tags=["code"],
    summary="Download the generated project as a zip archive",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "Deterministic zip of the generated project."}},
)
def download_project_code(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, revision: Revision = None
) -> Response:
    filename, data = code.archive(session, principal, project_id, revision)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api.post(
    "/projects/{project_id}/code/upgrade",
    response_model=UpgradeResult,
    tags=["code"],
    summary="Upgrade a hand-edited generated project to a newer revision, keeping the edits",
    description=(
        "Send the project zip you have been editing (as downloaded, then changed). The workspace reproduces the "
        "generated project it came from and merges your edits with the code generated for the target revision, "
        "three-way. Overlapping changes are marked inline as conflicts. Nothing is stored or executed."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def upgrade_project_code(
    request: Request,
    project_id: ProjectId,
    principal: CurrentPrincipal,
    session: DbSession,
    target: Annotated[
        int | None, Query(ge=1, le=MAX_REVISION, alias="to", description="Target revision; defaults to current.")
    ] = None,
) -> UpgradeResult:
    data = await request.body()
    return await run_in_threadpool(upgrade.run, session, principal, project_id, data, target)


# --------------------------------------------------------------------------- isolated builds (ADR-0015)


@api.post(
    "/projects/{project_id}/builds",
    response_model=BuildOut,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["builds"],
    summary="Queue a build of the generated project in the isolated runner",
    description=(
        "The API only records the request; a separate worker builds the project in a container with no "
        "network and no credentials (ADR-0015). One active build per project."
    ),
    responses={409: _PROBLEM, 429: _PROBLEM},
)
def create_build(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, revision: Revision = None
) -> BuildOut:
    return builds.request_build(session, principal, project_id, revision)


@api.get("/projects/{project_id}/builds", response_model=BuildPage, tags=["builds"], summary="Recent builds")
def list_project_builds(project_id: ProjectId, principal: CurrentPrincipal, session: DbSession) -> BuildPage:
    return builds.list_builds(session, principal, project_id)


@api.get("/projects/{project_id}/builds/{build_id}", response_model=BuildOut, tags=["builds"], summary="One build")
def get_project_build(
    project_id: ProjectId,
    build_id: Annotated[uuid.UUID, Path(description="Build identifier.")],
    principal: CurrentPrincipal,
    session: DbSession,
) -> BuildOut:
    return builds.get_build(session, principal, project_id, build_id)


# --------------------------------------------------------------------------- organization policies (ADR-0018)


@api.get("/org/policies", response_model=OrgPolicyOut, tags=["organization"], summary="The organization's policy set")
def get_org_policies(principal: CurrentPrincipal, session: DbSession, response: Response) -> OrgPolicyOut:
    result = org.get_policies(session, principal)
    response.headers["ETag"] = f'"v{result.version}"'
    return result


@api.put(
    "/org/policies",
    response_model=OrgPolicyOut,
    tags=["organization"],
    summary='Replace the organization\'s policy set (org-admin role, If-Match: "vN")',
)
def put_org_policies(
    body: OrgPolicyUpdate,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> OrgPolicyOut:
    result = org.put_policies(session, principal, if_match, body.policy)
    response.headers["ETag"] = f'"v{result.version}"'
    return result


@api.get(
    "/projects/{project_id}/policy",
    response_model=PolicyReport,
    tags=["organization"],
    summary="Organization policy findings for a spec revision",
)
def get_project_policy(
    project_id: ProjectId, principal: CurrentPrincipal, session: DbSession, revision: Revision = None
) -> PolicyReport:
    return org.report(session, principal, project_id, revision)


@api.get(
    "/org/design-systems",
    response_model=OrgThemesOut,
    tags=["organization"],
    summary="The organization's brand themes (select one in a spec with design_system.id = 'org-<id>')",
)
def get_org_themes(principal: CurrentPrincipal, session: DbSession, response: Response) -> OrgThemesOut:
    result = themes.get_themes(session, principal)
    response.headers["ETag"] = f'"v{result.version}"'
    return result


@api.put(
    "/org/design-systems",
    response_model=OrgThemesOut,
    tags=["organization"],
    summary='Replace the organization\'s brand themes (org-admin role, If-Match: "vN")',
)
def put_org_themes(
    body: OrgThemesUpdate,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> OrgThemesOut:
    result = themes.put_themes(session, principal, if_match, body.themes)
    response.headers["ETag"] = f'"v{result.version}"'
    return result


# --------------------------------------------------------------------------- identity and access (ADR-0021)


@api.get("/auth/config", response_model=AuthConfig, tags=["access"], summary="How the web app signs people in (public)")
def get_auth_config(request: Request) -> AuthConfig:
    oidc = request.app.state.settings.oidc
    if oidc is None:
        return AuthConfig(mode="dev")
    return AuthConfig(
        mode="oidc", issuer=oidc.issuer, client_id=oidc.web_client_id, scope=oidc.web_scope, audience=oidc.audience
    )


@api.get("/me", response_model=Me, tags=["access"], summary="Who the caller is")
def get_me(principal: CurrentPrincipal) -> Me:
    return Me(tenant_id=principal.tenant_id, user_id=principal.user_id, roles=sorted(principal.roles))


UserId = Annotated[str, Path(min_length=1, max_length=128, description="The person's user id.")]


def _members(session: Session, principal: Principal, project_id: uuid.UUID) -> MemberList:
    return MemberList(
        items=[
            MemberOut.model_validate(
                {"user_id": m.user_id, "role": m.role, "added_by": m.added_by, "added_at": m.added_at}
            )
            for m in access_admin.list_members(session, principal, project_id)
        ]
    )


@api.get("/projects/{project_id}/members", response_model=MemberList, tags=["access"], summary="Project members")
def list_project_members(project_id: ProjectId, principal: CurrentPrincipal, session: DbSession) -> MemberList:
    return _members(session, principal, project_id)


@api.put(
    "/projects/{project_id}/members/{user_id}",
    response_model=MemberList,
    tags=["access"],
    summary="Add a member or change their role (project admin)",
    responses={409: _PROBLEM},
)
def put_project_member(
    project_id: ProjectId, user_id: UserId, body: MemberUpdate, principal: CurrentPrincipal, session: DbSession
) -> MemberList:
    access_admin.set_member(session, principal, project_id, user_id, Role(body.role))
    return _members(session, principal, project_id)


@api.delete(
    "/projects/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["access"],
    summary="Remove a member (project admin)",
    responses={409: _PROBLEM},
)
def delete_project_member(
    project_id: ProjectId, user_id: UserId, principal: CurrentPrincipal, session: DbSession
) -> None:
    access_admin.remove_member(session, principal, project_id, user_id)


@api.get("/org/access", response_model=OrgAccessOut, tags=["organization"], summary="Organization access settings")
def get_org_access(principal: CurrentPrincipal, session: DbSession, response: Response) -> OrgAccessOut:
    version, value = access.settings_for(session, principal.tenant_id)
    response.headers["ETag"] = f'"v{version}"'
    return OrgAccessOut(version=version, access=value)


@api.put(
    "/org/access",
    response_model=OrgAccessOut,
    tags=["organization"],
    summary='Replace the access settings (org-admin role, If-Match: "vN")',
    responses={412: _PROBLEM, 428: _PROBLEM},
)
def put_org_access(
    body: OrgAccessUpdate,
    principal: CurrentPrincipal,
    session: DbSession,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> OrgAccessOut:
    version = access_admin.put_settings(session, principal, if_match, body.access)
    response.headers["ETag"] = f'"v{version}"'
    return OrgAccessOut(version=version, access=body.access)


# --------------------------------------------------------------------------- deletion and audit (ADR-0022)


@api.delete(
    "/projects/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["projects"],
    summary="Delete a project (project admin); an organization admin can restore it for a limited time",
)
def delete_project(
    project_id: ProjectId,
    principal: CurrentPrincipal,
    session: DbSession,
    confirm_name: Annotated[str, Query(max_length=200, description="The project's exact name, as confirmation.")],
) -> None:
    deletion.delete_project(session, principal, project_id, confirm_name)


@api.get(
    "/org/deleted-projects",
    response_model=DeletedProjectList,
    tags=["organization"],
    summary="Deleted projects that can still be restored (org-admin role)",
)
def list_deleted_projects(principal: CurrentPrincipal, session: DbSession) -> DeletedProjectList:
    return DeletedProjectList(
        items=[
            DeletedProject(id=p.id, name=p.name, deleted_at=p.deleted_at, deleted_by=p.deleted_by)
            for p in deletion.list_deleted(session, principal)
        ]
    )


@api.post(
    "/org/deleted-projects/{project_id}/restore",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["organization"],
    summary="Restore a deleted project (org-admin role)",
)
def restore_project(project_id: ProjectId, principal: CurrentPrincipal, session: DbSession) -> None:
    deletion.restore(session, principal, project_id)


@api.get(
    "/org/audit",
    response_model=AuditPage,
    tags=["audit"],
    summary="The organization's whole audit trail, including deleted projects (org-admin role)",
)
def list_org_audit(
    principal: CurrentPrincipal, session: DbSession, limit: Limit = 50, cursor: Cursor = None
) -> AuditPage:
    return service.list_org_audit(session, principal, limit, cursor)


@api.get("/org/usage", response_model=UsageOut, tags=["organization"], summary="The organization's AI usage")
def get_org_usage(principal: CurrentPrincipal, session: DbSession) -> UsageOut:
    return UsageOut(
        daily_token_limit=usage.daily_limit(session),
        used_today=usage.used_today(session, principal.tenant_id),
        days=[
            UsageDay(day=d.day, runs=d.runs, tokens=d.tokens, cost_usd=float(d.cost_usd))
            for d in usage.history(session, principal)
        ],
    )
