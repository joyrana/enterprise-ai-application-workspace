# ADR-0023: Deployment: two images, Compose or Helm, builds on their own host

- Status: Accepted · Date: 2026-12-24

## Context

There was nothing to deploy: no image for the API or the web app, no order for migrations, and no
content security policy.

## Decision

- **One image for the API, the run worker, migrations and maintenance**, with different commands,
  and one for the web app. Both run without root, with a read-only root file system and no
  capabilities. The web image also forwards `/api`, so the browser needs one origin and no CORS.
- **Compose for one host, Helm for Kubernetes.** Neither exposes PostgreSQL. The chart expects a
  managed database.
- **Migrations run first**, under a lock, and only add to the schema. During an upgrade the
  previous version keeps serving on the new schema. `/readyz` fails while the schema is older than
  the code needs. Removing a column therefore takes two releases.
- **Content-Security-Policy:** no inline scripts, and connections only to the workspace itself and
  the identity provider. Styles may be inline because Fluent UI inserts them at run time. The
  browser tests run under the same policy, read from the nginx template.
- **API docs are off in production** (`API_DOCS=true` turns them on).
- **Secrets as files:** `DATABASE_URL`, `MODEL_API_KEY` and `HF_TOKEN` accept a `_FILE` variant.
- **Builds stay off the cluster.** The build worker controls a container runtime, which would be a
  way out of the cluster. It runs on its own host, with gVisor (`BUILD_RUNNER_RUNTIME=runsc`).

## Consequences

- CI builds both images, starts the Compose file, checks it from outside, installs the chart on a
  cluster and upgrades it under constant traffic. Any failed request fails the job.
- TLS is the operator's: an ingress, a load balancer or a reverse proxy.
- The build host needs database access and is set up separately (`deploy/build-host`).
- gVisor itself is not exercised in CI.
