# Runbooks

One section per alert in `deploy/monitoring/alerts.yaml`. Every log line is JSON. Search by
`request_id`, `run_id` or `trace_id`. The web app shows the request id on every error.

## Service targets

| Target | Measured by |
|---|---|
| 99.5 % of API requests succeed over 30 days | `workspace_http_requests_total` |
| 95 % of reads finish within 1 s | `workspace_http_request_duration_seconds` |
| AI runs start within 60 s | `workspace_queue_oldest_seconds`, `workspace_ai_run_wait_seconds` |

These are starting points. Adjust them, and the alerts, after a month of real traffic.

## WorkspaceErrorsHigh

1. Find the route: `sum by (route) (rate(workspace_http_requests_total{status=~"5.."}[10m]))`.
2. Search the API log for `unhandled error`. The entry holds the exception and `request_id`.
3. If it started with a deployment, deploy the previous images. They work with the newer schema.

## WorkspaceReadsSlow

1. Find the route by adding `route` to the query's `sum by`.
2. If `workspace_db_connections_in_use` is near 10, look for long queries in `pg_stat_activity`.
3. If `/code`, `/ui` or `/impact` dominate, generation is using the CPU: add API replicas.

## WorkspaceDown

No API process reports metrics. Check that the pods run and that Prometheus can reach the metrics
port. `/readyz` says whether the service itself works.

## WorkspaceDatabaseUnreachable

1. Check the database and the network path to it. The API log holds the driver's error.
2. The API and workers recover on their own when it returns. AI runs in progress start again after
   their lease expires, within about a minute.
3. If data is lost, follow [restore](backup-and-restore.md).

## WorkspaceModelOutage

1. See why: `sum by (outcome) (rate(workspace_model_calls_total[5m]))`.
   - `auth`: the credentials were rejected. Replace the secret and restart the API and workers.
   - `rate_limited`: lower `RUN_WORKER_CONCURRENCY` or raise the provider's quota.
   - `provider_unavailable`, `timeout`: check the provider's status page or the model server.
2. After 5 failures in a row a process stops calling the provider for 30 s, so runs fail fast.
   Everything except AI keeps working. People can start their runs again afterwards.
3. There is no automatic fallback to another model, on purpose (ADR-0007).

## WorkspaceQueueStuck

1. Are workers running? For `ai_runs`, the run worker; for `builds`, the build host.
2. Search their log for `worker step failed`: usually the database or the container runtime.
3. If they are healthy but behind, add workers. Nothing in the queue is lost meanwhile.

## WorkspaceWorkersLosingLeases

Workers stall long enough for another one to take over, and tokens are spent twice. Look for
memory limits being reached, CPU throttling, or slow connections to the database.

## An organization reached its AI limit

People see "The daily AI limit is used up". Usage is on the Organization page. To raise the limit
for everyone, set `TENANT_DAILY_TOKEN_LIMIT` and restart the API and workers. It resets at midnight
UTC.
