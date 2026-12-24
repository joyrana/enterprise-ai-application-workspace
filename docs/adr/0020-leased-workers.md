# ADR-0020: Leased workers on PostgreSQL for AI runs and builds

- Status: Accepted · Date: 2026-12-24

## Context

AI runs executed as background tasks inside the API process. A restart lost queued and running
work, lost runs kept counting toward the tenant's limit, and a run given up as stale could still
finish and overwrite that decision. Builds had a worker, but the same late-write problem.

## Decision

- **A separate run worker** (`python -m workspace_api.run_worker`) claims work from PostgreSQL
  with `FOR UPDATE SKIP LOCKED`. No broker is added: the queue is the table, so queueing is part
  of the same transaction as the request, its audit event and any workflow checkpoint.
- **Leases.** A claim writes a random token and an expiry 60 s ahead. A heartbeat renews it every
  15 s, up to the run's own deadline. An expired lease lets another worker start the work again.
- **Fencing.** A result is stored only if the token still matches, checked under a row lock in the
  transaction that stores it. A late result is discarded and logged.
- **Bounded attempts:** 3 for runs, 2 for builds. After that the work fails visibly, together with
  its workflow step. Starting a run again is safe because a run only proposes changes.
- **Limits are atomic.** Counting and inserting happen under a per-tenant advisory lock.
- **Workers survive outages.** Database errors are retried with a growing, jittered pause.
  SIGTERM stops new claims and lets current work finish.
- `RUN_EXECUTION=inline` keeps the old single-process mode for development. It is refused when
  `APP_ENV=production`.

## Consequences

- A run interrupted by a crash may call the model twice, so its tokens can be spent twice.
- A crash is noticed after up to 60 s, not immediately.
- Polling adds up to 1 s of latency per run. `LISTEN/NOTIFY` can remove it if that matters.
- The build image ends any build after 900 s, so a container cannot outlive a dead worker for long.
