# Enterprise AI Application Workspace

An agentic workspace that turns natural-language business requirements into well-specified,
designed, generated, tested and validated enterprise applications, while honoring an
organization's design system, engineering conventions, accessibility requirements and
security policies.

> **Status: Milestones 0–8 are implemented as described in the roadmap, with the limits listed
> there.** The platform is not complete: see "Known gaps" and [docs/status.md](docs/status.md).
> What exists:
> - projects, the canonical specification, revision history, the audit trail and the workspace UI;
> - AI skills with routing and human review, and checkpointed multi-step workflows;
> - deterministic generation of React + Fluent 2 and Angular + Material 3 apps from one UI IR;
> - isolated builds in a locked-down container;
> - edit preservation by three-way merge, and change-impact preview;
> - organization policies and brand themes;
> - an evaluation harness with intervals, pinned datasets, an untuned holdout and an end-to-end benchmark.
>
> **`AUTH_MODE=dev` trusts request headers and is for local use only.** Use `AUTH_MODE=oidc`
> (ADR-0021) for anything other people can reach.

## Architecture at a glance

The trust boundaries are drawn as boxes:
- Model output and generated code cross them only as validated data.
- Nothing generated runs inside the workspace.

```mermaid
flowchart LR
  user(["Analyst / engineer / org admin"]) --> web

  subgraph browser["Browser"]
    web["workspace-web<br/>React 18 · Fluent UI v9<br/>OpenAPI-typed client"]
  end

  subgraph api["services/api · FastAPI modular monolith"]
    routes["Routes<br/>transport only · RFC 9457 errors"] --> svc["Services<br/>tenancy · roles · transactions · audit"]
    svc --> spec["application-spec<br/>typed, versioned source of truth"]
    svc --> sdk["skill-sdk<br/>router · safety screen · workflow state machine"]
    sdk --> skills["skills/<br/>discovery · criteria · conflicts · screen design"]
    skills --> gw["model-gateway<br/>schema validation · budgets · circuit breaker"]
    svc --> pol["org-policy<br/>typed rules · error findings block"]
    svc --> ds["design-system<br/>UI IR v1 · Fluent 2 and Material 3 contracts · brand themes"]
    ds --> cgr["codegen-react<br/>allowlisted printer · manifest · three-way merge"]
    ds --> cga["codegen-angular<br/>TEXT literals · allowlisted templates"]
  end

  subgraph data["Data"]
    db[("PostgreSQL 16<br/>spec revisions · runs · workflows · builds · org settings · audit")]
  end

  subgraph models["Model providers · untrusted output"]
    hf["Qwen<br/>HF Inference Providers / self-hosted"]
    ol["gpt-oss<br/>Ollama"]
  end

  subgraph runner["Build worker · separate process"]
    br["build-runner<br/>verify archive, then container with no network"]
  end

  subgraph ci["CI · example and benchmark apps"]
    build["strict tsc · Vite · ng build<br/>Playwright + axe · benchmark"]
  end

  web -- "/api/v1" --> routes
  svc --> db
  gw -- "OpenAI-compatible HTTP" --> hf
  gw --> ol
  cgr -. "files + SHA-256 manifest" .-> web
  cga -. "files + SHA-256 manifest" .-> web
  db -. "queued builds" .-> br
  cgr -. "example specs" .-> build
  cga -. "example specs" .-> build
```

## What works today

- **Canonical application spec** (`packages/application-spec`): a versioned, strictly typed
  source of truth with explicit `unknown` / `proposed` / `confirmed` status, provenance
  (user, model, derived, system), referential validation, server-stamped artifact revisions,
  canonical hashing and an exported JSON Schema.
- **API** (`services/api`): create and list projects, read and save spec revisions with
  optimistic concurrency (`ETag` / `If-Match`), idempotent creation, per-tenant isolation,
  audit trail, RFC 9457 errors and an OpenAPI document.
- **Workspace web** (`apps/workspace-web`): React + Fluent UI v9 shell, projects list and
  creation, requirement-status overview, spec editor with validation and conflict handling,
  revision history and audit views.
- **AI discovery** (`packages/model-gateway`, `packages/skill-sdk`, `skills/`): describe an
  application in plain language; Qwen (Hugging Face or self-hosted) or gpt-oss (Ollama)
  proposes objective, domain, personas, requirements, assumptions and open questions; you
  accept, confirm or reject each proposal, and accepted ones become one new revision with
  model provenance. Confirmed facts are never overwritten by later runs.
- **More skills and routing**: `acceptance-criteria` (Given/When/Then for requirements
  without criteria) and `requirements-conflict-detection` (contradictions and duplicates
  raised as blocking questions), and `screen-design` (proposes the screens the spec still
  needs; accepted screens feed the design preview). Requests are routed by preconditions first; the model only
  chooses when several skills apply, and you can always pick a skill yourself (ADR-0009).
- **Code generation** (ADR-0014): each spec revision yields a complete, static
  Vite + React + TypeScript + Fluent 2 project:
  - screens, forms with validation, and navigation actions;
  - paged, sortable and searchable tables, with Edit and a confirmed Delete;
  - the specification's access rules: each role sees only what it may do (ADR-0025);
  - sign-in with OpenID Connect, exact money, file uploads and protection against lost updates;
  - an OpenAPI contract for the backend, with the roles each request needs. Until `config.json`
    names a backend, the app is a preview that keeps records in the browser.

  Every file carries a provenance header, dependencies come with a lockfile, and a SHA-256
  manifest lists every file. Each app has its own tests. In the Code tab you can browse the files, diff any two
  revisions and download a zip. CI builds example apps (including one running against a
  contract-following test server), drives create/edit/delete in Chromium and checks every
  route with axe. The workspace never runs generated code.
- **Isolated builds** (ADR-0015): the Code tab queues a build, and a separate worker builds the
  project. It first verifies the archive (manifest hashes, exact pins, no links or traversal),
  then builds in a container with no network, no credentials, read-only mounts and resource
  limits. CI probes the sandbox with a hostile project on every PR.
- **Edit preservation and impact** (ADR-0016): upload an edited copy, and the workspace
  reproduces the project it came from and merges your edits with the regenerated code
  three-way, marking conflicts. Before saving a spec change, *Preview impact* lists the
  entities, screens and files it would change.
- **Angular + Material 3** (ADR-0017): projects with `framework: angular` generate standalone,
  zoneless Angular 22 apps with typed reactive forms and Material components, from the same UI IR
  and with the same data, access and sign-in code.
- **Organization policies and brand themes** (ADR-0018, ADR-0019): organization admins define
  typed rules (for example forbidden components or sensitive-field classification); error
  findings block generation. Brand themes, checked for WCAG contrast, restyle generated
  Fluent 2 and Material 3 apps.
- **Resilience:** a shared circuit breaker fails runs fast during model outages, and stuck runs
  and builds are recovered automatically.
- **Screens and design systems** (ADR-0013): the spec's screens (or, when none exist, its data
  entities) are turned into a typed UI intermediate representation, checked for
  accessibility rules and references, and mapped to Fluent 2 components through a contract
  pinned to the installed Fluent version. The Screens tab previews them with real Fluent
  components; nothing is executed.
- **Multi-step workflows** (ADR-0012): the requirements pipeline runs discovery, then
  acceptance criteria, then a conflict check, pausing for your review after each step. Its
  progress is checkpointed in PostgreSQL, so a crash never loses or repeats an applied step.
  A failed step can be retried a bounded number of times.
- **Prompt-injection screening** (ADR-0011): instruction-like text in a request is flagged
  as you type, the model is warned, and proposals that repeat the flagged text are marked
  and start as *Reject*. It is advisory; the structural review controls remain the boundary.
- **Evaluation** (`evals/`): discovery scenarios with deterministic checks, and a labeled
  routing set scored for a lexical baseline (in CI) and for the model router (opt-in).
- **CI**: lint, format, strict typing, unit and PostgreSQL integration tests, contract drift
  checks, production build, dependency audit, secret scan.

## How it works

### From a sentence to a running app

Each arrow into the specification passes through a person's decision. Everything after the
spec is deterministic code, so the same revision always yields byte-identical output.

```mermaid
flowchart TD
  req["Plain-language request"] --> screen{"Injection screen<br/>injection-scan@2"}
  screen --> route{"Router<br/>preconditions first,<br/>model picks only among eligible skills"}
  route --> skill["Skill run<br/>budgeted model call → schema-validated JSON"]
  skill --> props["Typed proposals<br/>with provenance, flagged ones default to Reject"]
  props --> review{"Human review<br/>accept · confirm · reject"}
  review -- "accepted" --> rev[("New spec revision<br/>immutable · ETag / If-Match · audited")]
  review -- "rejected" --> drop["Discarded, recorded in audit"]
  rev --> ir["Derive UI IR v1<br/>screens or entity list/form screens"]
  ir --> val{"Validate IR<br/>a11y · references · ids"}
  val -- "errors" --> blocked["Generation refused<br/>issues shown with JSON paths"]
  val -- "ok" --> adapt["Fluent 2 adapter<br/>render tree from a pinned contract"]
  adapt --> preview["Screens tab<br/>allowlisting interpreter, no code executed"]
  adapt --> gen["codegen-react<br/>JSON-literal printing, component allowlist"]
  gen --> out["Project files · manifest · deterministic zip"]
  out --> diff["Diff vs. any earlier revision → review"]
  out --> ci["CI: tsc · build · browser tests · axe"]
```

### One AI step, end to end

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant W as Workspace web
  participant A as API
  participant S as Skill SDK
  participant G as Model gateway
  participant M as Qwen / gpt-oss
  participant DB as PostgreSQL

  U->>W: Describe the need
  W->>A: POST /runs (Idempotency-Key)
  A->>S: screen text (advisory flags)
  A->>DB: run queued
  A-->>W: 202 Accepted
  S->>S: route: preconditions, then model choice among candidates
  S->>G: prompt with untrusted-content notice + JSON schema
  G->>M: chat completion (bounded tokens, calls, deadline)
  M-->>G: answer
  G->>G: extract and validate JSON, bounded retry on invalid output
  G-->>S: typed result or explicit failure
  S->>DB: proposals with model provenance (atomic claim, no double apply)
  W->>A: poll run
  A-->>W: proposals, echo flags
  U->>W: Accept / confirm / reject each
  W->>A: POST /runs/{id}/apply with decisions (If-Match)
  A->>DB: one new spec revision + audit event, in one transaction
```

### Checkpointed workflows

The requirements pipeline (discover → acceptance criteria → conflict check) is a pure state
machine whose state is stored in PostgreSQL in the same transaction as each step's result
(ADR-0012). A crash never loses or repeats an applied step.

```mermaid
stateDiagram-v2
  [*] --> running
  running --> awaiting_review: step proposed changes
  running --> running: step had nothing to propose, next step starts
  awaiting_review --> running: decisions applied, next step
  running --> failed: step failed
  failed --> running: resume (at most 2 attempts)
  awaiting_review --> completed: last step reviewed
  running --> completed: last step done
  running --> cancelled
  awaiting_review --> cancelled
  failed --> cancelled
  completed --> [*]
  cancelled --> [*]
```

### Inside a generated app

```mermaid
flowchart LR
  subgraph app["Generated app · Vite + React + Fluent 2"]
    routes["Router<br/>screens the role may open"] --> list["List screens<br/>pages · sort · search · Edit · Delete"]
    routes --> form["Form screens<br/>constraints · Field errors · ?id= edits"]
    list --> store{{"Store interface<br/>one per entity"}}
    form --> store
    access["access.ts<br/>roles from the specification"] --> routes
    session["session.ts<br/>config.json · OpenID Connect"] --> access
  end
  store -- "no backend: preview" --> local[("localStorage<br/>memory fallback")]
  store -- "apiUrl in config.json" --> http["HTTP store<br/>token · If-Match"]
  http --> backend["Your backend<br/>implements api/openapi.json<br/>checks x-required-roles"]
```

## AI safety, evaluations and guardrails

Models only fill typed proposals; a person accepts each one into an immutable spec revision, and everything after the spec is deterministic code. The AI-specific controls:

| Practice | How it's done | Reference |
|---|---|---|
| **Prompt-injection screen** | `skill_sdk.safety.scan_text` (`injection-scan@2`) flags instruction overrides, role reassignment, prompt exfiltration, chat-template markup, workflow tampering and output directives, after folding fullwidth and styled letters and removing zero-width, soft-hyphen and bidi characters. It warns while the person types and on the run | ADR-0011 |
| **Delimited untrusted text** | Requests and retrieved text go to models inside delimiters, with a security note placed after the data, never inside it | ADR-0011 |
| **Echo detection** | Proposals that repeat phrases found only in flagged sentences are marked and start as **Reject**; accepting one is audited | ADR-0011 |
| **Constrained routing** | Preconditions in code decide which skills are eligible; the model picks only among those | ADR-0009 |
| **Validated output** | Every model reply is JSON-schema-validated with bounded repair retries; nothing unvalidated becomes a proposal | ADR-0007 |
| **Human in the loop** | Proposals never change the spec by themselves; confirmed facts are never overwritten by later runs | ADR-0008 |
| **Safe generation** | Spec text is emitted only as escaped JSON literals, with allowlisted components and props; the preview interprets an allowlist and runs no code; the API never builds or runs output | ADR-0014 |
| **Budgets** | Per-run call, token and deadline budgets; no silent fallback between models | ADR-0007 |
| **Secrets** | Never in prompts, generated code or bundles; secret scanning in CI | ADR-0006 |

**Evaluations** (`evals/`, recorded with exact conditions in [docs/status.md](docs/status.md)):

| Suite | What it measures |
|---|---|
| `injection` | Screen precision and recall on a development set (100% / 89%, 0/19 false positives), plus an untuned **holdout** that is reported but never tuned against (recall 33%, 0/12 false positives) |
| `discovery` | Whether an injected request leaks into proposals or is resisted, including camouflaged injections that evade the screen |
| `routing` | Skill choice against labelled requests, offline and against a real model via Ollama in CI |
| `screens` | UI derivation, including echoed injections that must still fail |

**Known limit:** the screen's recall on unseen phrasings is low, which is why it's advisory and the structural controls (proposals, review, echo marking, deterministic generation) are what protect the spec.

## Engineering practices

| Practice | How it is applied here | Reference |
|---|---|---|
| Human in the loop for consequential changes | Model output is only ever a *proposal*; a person accepts it into a new spec revision. Confirmed facts are never overwritten by later runs | ADR-0008 |
| Deterministic code where it suffices | Routing preconditions, workflow control flow, UI derivation and code generation are plain code; models only fill typed proposals | ADR-0009, 0012, 0014 |
| Typed, versioned contracts | Spec schema, UI IR v1, the design-system contract and OpenAPI are exported, drift-checked in CI and turned into TypeScript types | ADR-0002, 0005, 0013 |
| Untrusted model output and retrieved text | JSON-schema validation, an injection screen with echo detection, an untrusted-content notice in prompts, and flagged proposals that default to Reject | ADR-0011 |
| Bounded cost and retries | Per-run budgets (calls, tokens, deadline), bounded repair retries, bounded workflow resume, no silent fallback between models | ADR-0007 |
| Untrusted generated code | Spec text is emitted only as escaped JSON literals; components and props are allowlisted; the API never builds or runs output; CI is the execution boundary | ADR-0014 |
| Reproducibility and provenance | Byte-identical output per revision, provenance headers, SHA-256 manifest, exact dependency pins equal to the lockfile | ADR-0014 |
| Accessibility by default | IR rules (one h1, heading order, labels), Fluent semantics, axe WCAG 2.1 AA checks in CI on the workspace and on generated apps | ADR-0013, 0014 |
| Data integrity | Optimistic concurrency (`ETag` / `If-Match`), idempotent creation, tenant scoping, audit trail, immutable revisions | ADR-0003, 0004 |
| Measured, not asserted | Evaluation sets for discovery, routing and injection; results are recorded with their exact conditions in [docs/status.md](docs/status.md), by evidence tier | ADR-0010 |
| Supply chain | Locked dependencies, SHA-pinned GitHub Actions, dependency audit, CodeQL, image scans, secret scan, signed release images with an SBOM; secrets never in prompts, code or bundles | ADR-0006, 0026 |

Known gaps:
- builds use container isolation unless you configure gVisor;
- the backend of a generated app is specified (`api/openapi.json`), not generated;
- business rules, integrations and conditional access rules are reported, not generated;
- the injection screen's recall on unseen phrasings is low (33% on the holdout).

The [threat model](docs/security/threat-model.md) tracks these.

## Quick start

Prerequisites: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 22, Docker.

```bash
cp .env.example .env            # placeholders; adjust if needed
docker compose up -d postgres   # local database on 127.0.0.1:5432

uv sync
set -a; . ./.env; set +a
(cd services/api && uv run alembic upgrade head)
uv run python -m workspace_api.seed        # optional demo project (tenant "demo")
uv run uvicorn workspace_api.main:app --reload --port 8000
```

In a second terminal:

```bash
cd apps/workspace-web
npm ci
npm run dev                     # http://localhost:5173 (proxies /api to :8000)
```

API docs: http://localhost:8000/docs

AI runs execute inside the API by default. To run them in a separate, crash-safe worker, as in
production (ADR-0020), set `RUN_EXECUTION=worker` for the API and start:

```bash
uv run python -m workspace_api.run_worker
```

Optional: isolated builds of generated projects (ADR-0015) need Docker and a separate worker:

```bash
docker build -f services/build-runner/Dockerfile -t workspace-build-runner:local .
uv run python -m workspace_api.build_worker     # claims builds queued from the Code tab
```

## Tests

```bash
uv run pytest                                        # DB tests skip unless DATABASE_URL is set
REQUIRE_DB=1 DATABASE_URL=postgresql+psycopg://workspace:change-me@localhost:5432/workspace uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy packages/application-spec/src services/api/src

cd apps/workspace-web && npm run lint && npm run typecheck && npm test && npm run build
```

Integration tests create and drop a temporary database per run, so they need a role that may
create databases (the docker-compose user can).

After changing API routes or the spec schema, regenerate contracts:

```bash
uv run python -m workspace_api.export --out contracts
(cd apps/workspace-web && npm run gen:api)
```

## Repository layout

```
apps/workspace-web/          React + Fluent UI v9 workspace
services/api/                FastAPI service, Alembic migrations, tests
services/build-runner/       Isolated, offline container builds of generated projects (ADR-0015)
packages/codegen-angular/    Deterministic Angular + Material 3 code generator (ADR-0017)
packages/org-policy/         Organization policy rules and evaluation (ADR-0018)
toolchains/                  Locked React and Angular toolchains of generated projects
packages/application-spec/   Canonical spec library (no web/DB dependencies)
packages/model-gateway/      Model providers (HF router, self-hosted, Ollama), validation, budgets
packages/skill-sdk/          Skill manifests, registry, commands, router, safety, workflows
packages/design-system/      UI IR, design-system contracts, Fluent 2 adapter
packages/codegen-react/      Deterministic React + Fluent 2 code generator
skills/                      Built-in skills (discovery, acceptance criteria, conflict check, screen design)
evals/                       Evaluation datasets and runners
contracts/                   Generated OpenAPI + JSON Schema (drift-checked in CI)
scripts/                     CI helpers and end-to-end test servers (fake model, fake data API)
docs/                        Assessment, architecture, ADRs, threat model
.github/workflows/           CI and lockfile regeneration
```

## AI models

Discovery works with **Qwen** (Hugging Face Inference Providers or self-hosted weights) and
**gpt-oss on Ollama** through one OpenAI-compatible adapter. Model output is always
validated, there is no silent fallback between models, and confidential projects are kept
off remote providers. See [ADR-0007](docs/adr/0007-model-providers.md) and
[ADR-0008](docs/adr/0008-proposals-decisions-and-runs.md).

Local quick start with gpt-oss:

```bash
ollama pull gpt-oss:20b
export MODEL_PROFILE=ollama MODEL_ID=gpt-oss:20b
uv run uvicorn workspace_api.main:app --reload --port 8000   # then open a project → Discovery
```

Evaluate the configured model (writes JSON and Markdown reports):

```bash
uv run python -m workspace_evals.discovery --repeats 3 --out reports/evals
uv run python -m workspace_evals.routing --method router --repeats 3 --out reports/evals
uv run python -m workspace_evals.routing --method lexical   # baseline, no model needed
uv run python -m workspace_evals.injection                  # detector precision/recall, no model needed
```

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| 0 | Repository assessment, plan, ADRs | Done ([assessment](docs/assessment/milestone-0.md)) |
| 1 | Foundation: spec, persistence, API, workspace shell, CI | Done |
| 2a | Model gateway (Qwen / gpt-oss), skill SDK, business discovery with human review, discovery evals | Done |
| 2b | Acceptance-criteria and conflict-detection skills, two-stage routing, routing evals | Done |
| 2c | Real-model evaluation (Ollama + Qwen in CI), Playwright E2E with axe | Done |
| 2d | Prompt-injection hardening, checkpointed workflows, eval diagnostics and variance | Done (HF-router and gpt-oss baselines need a token / local run) |
| 3 | Design-system contracts, Fluent 2 adapter, UI intermediate representation | Done (entity/navigation proposals open) |
| 4 | React generation, isolated builds, preview, diff review | Done (ADR-0014, ADR-0015). The isolated runner builds React projects only |
| 5 | Incremental changes, edit preservation, resilience | Done: three-way merge upgrades (ADR-0016), impact preview, circuit breaker, stale-run and stale-build recovery |
| 6 | Angular + Material 3 | Done: same IR, CI-built and axe-tested (ADR-0017). No edit/delete row actions or HTTP store for Angular yet |
| 7 | Organization design systems and policies | Done: typed policies (ADR-0018) and brand themes (ADR-0019) |
| 8 | Research-grade evaluation | Done: intervals, pinned datasets, untuned holdout, end-to-end benchmark ([protocol](docs/evaluation/protocol.md)) |

## Real-model evaluation

`Actions → Real-model evaluation (Ollama) → Run workflow` evaluates routing and discovery
against an open-weight model served by Ollama on the CI runner (default `qwen3:4b-instruct`,
CPU only, no secrets). Latest results and their exact conditions are in
[docs/status.md](docs/status.md). End-to-end browser tests with axe accessibility checks run on
every PR (`cd apps/workspace-web && npm run e2e` locally, with the API and
`scripts/e2e/fake_openai_server.py` running).

## Documentation

- [Implementation status, verified results and known limitations](docs/status.md)
- [Evaluation protocol: claims, metrics, thresholds](docs/evaluation/protocol.md)
- [Milestone 0 assessment and acceptance criteria](docs/assessment/milestone-0.md)
- [How to deploy](docs/operations/deploy.md) and [back up](docs/operations/backup-and-restore.md)
- [Architecture overview](docs/architecture/overview.md)
- [Architecture decision records](docs/adr/README.md)
- [Threat model](docs/security/threat-model.md)
