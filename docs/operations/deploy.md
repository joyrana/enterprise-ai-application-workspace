# Deploy

You need PostgreSQL 16, an OpenID Connect provider and something that terminates TLS.

## 1. Register the web app with your identity provider

- A **public client** using authorization code + PKCE, with no secret.
- Redirect URI: `https://<your address>/auth/callback`. Sign-out URI: `https://<your address>`.
- Access tokens must carry this API's audience and a claim with the organization's id, made of
  lowercase letters, digits and hyphens. Name that claim in `OIDC_TENANT_CLAIM`.
- Map the group whose members administer an organization with
  `OIDC_ROLE_MAP="Workspace Admins=org-admin"`.
- Keep access tokens short-lived, for example 10 minutes: removing a person takes effect when
  theirs expires.

## 2a. One host: Compose

Needs Docker Compose 2.17 or later.

```bash
cp deploy/.env.example deploy/.env    # fill it in
docker compose -f deploy/compose.yml --env-file deploy/.env up -d --build
```

Add `--profile ai` to run AI work. Point your TLS proxy at `127.0.0.1:8080`.

## 2b. Kubernetes: Helm

Create the database with an ordinary role (see `deploy/docker/init-database.sh`), then:

```bash
kubectl create secret generic workspace-secrets \
  --from-literal=DATABASE_URL='postgresql+psycopg://workspace:<password>@<host>:5432/workspace?sslmode=require'

helm upgrade --install workspace deploy/helm/workspace --wait \
  --set image.api=<registry>/workspace-api@sha256:<digest> \
  --set image.web=<registry>/workspace-web@sha256:<digest> \
  --set existingSecret=workspace-secrets \
  --set oidc.issuer=https://login.example.com/realms/acme \
  --set oidc.webClientId=workspace-web \
  --set ingress.enabled=true --set ingress.host=workspace.example.com --set ingress.tlsSecret=workspace-tls
```

`deploy/helm/workspace/values.yaml` describes every setting.

## 3. Isolated builds (optional)

Use a separate host with Docker and [gVisor](https://gvisor.dev/docs/user_guide/install/). Build
the runner image there, install the unit in `deploy/build-host`, and set
`BUILD_RUNNER_RUNTIME=runsc`.

## 4. Upgrade and roll back

Take a backup ([procedure](backup-and-restore.md)), then repeat step 2 with the new images.
Migrations run first. To roll back, deploy the previous images: they work with the newer schema.
Do not downgrade the schema.

## Scale

- `api.maxReplicas` and `web.maxReplicas` turn on scaling by CPU. The cluster needs metrics-server.
- Each API pod opens up to 10 database connections, and each worker up to 11 by default. Keep the
  total below the database's `max_connections`, or put a pooler in transaction mode in between.
- Add workers when AI runs wait: see the alert `WorkspaceQueueStuck`.

## If people see "The workspace is busy or restarting"

The API answered 503 because the database was away, a query took longer than 15 s, or something held
a lock for more than 5 s. The log line `database unavailable` names the cause:

- `QueryCanceled`: a slow query. Check the database's load.
- `LockNotAvailable`: another session blocks a table. `pg_blocking_pids` shows which one.
- `TimeoutError`: every connection of the pod was in use. Add API replicas.
- Anything else: the database cannot be reached.

## If `/readyz` returns 503

The API log says which of these it is:

- the database cannot be reached;
- the migrations have not run;
- the database role is a superuser or has `BYPASSRLS`, so row-level security would not apply.
