# ADR-0024: Metrics, traces and limits

- Status: Accepted · Date: 2026-12-24

## Context

Operators could not see failures, waiting work or cost. Budgets applied to one run at a time, so
nothing stopped an organization, or a script, from starting runs all day.

## Decision

- **Prometheus metrics** on a separate port (`METRICS_PORT`), not on the public API. Labels use
  route templates, skills and models, never tenant ids, user ids or text.
- **The API reports the queue**, not the workers: the queue matters most when no worker is alive.
- **OpenTelemetry traces** when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. A queued run keeps the trace of
  the request that started it, so its execution in the worker appears in the same trace. Log lines
  carry the trace id. Spans hold sizes and outcomes, never prompts or answers.
- **Alerts are code**, with tests that inject an outage and a stuck queue, and a runbook each.
- **Daily token limit per organization** (`TENANT_DAILY_TOKEN_LIMIT`, 5 million by default, 0 for
  none). Usage is added in the transaction that stores a run's result.
- **Request limit per person** (`RATE_LIMIT_PER_MINUTE`, 600 by default). Generating code counts
  five times. Both limits answer 429 with `Retry-After`.

## Consequences

- A run's tokens are known only when it ends, so an organization can pass its limit by what its
  last three runs use.
- Tokens spent by a worker that crashed mid-run are not counted.
- The request limit is per API process, so it grows with the number of replicas. It protects
  against accidents, not against a distributed attack: that is the ingress's job.
- One limit applies to every organization. Limits per organization can be added to
  `org_settings` when someone needs them.
