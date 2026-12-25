# ADR-0022: Data protection: row-level security, audit, deletion and retention

- Status: Accepted · Date: 2026-12-24

## Context

Tenant isolation depended on every query carrying the right filter. The audit trail could be
edited, and disappeared with its project. Nothing could be deleted on request or expired. A
project nobody had classified could be sent to a remote model. Injection screening looked only at
the current request, not at specification text that every later prompt quotes.

## Decision

**Row-level security** on every table. Each transaction sets `app.tenant_id`, and policies compare
rows with it. A session without a tenant sees nothing. `FORCE` makes the policy bind the table
owner too, so one ordinary database role is enough. Workers use `'*'` only to look for work, then
switch to the tenant of the work they claimed. The service layer keeps its own filters.

In production `/readyz` fails if the database role is a superuser or has `BYPASSRLS`, because
PostgreSQL would ignore the policies.

**Audit trail.** A trigger refuses updates and deletes. Retention is the one exception, through a
setting that ends with its transaction. Events no longer reference projects by foreign key, so
they outlive them. Organization admins can read the whole trail.

**Deletion** hides a project at once, ends its work and discards late results. An organization
admin can restore it for `DELETED_PROJECT_DAYS` (30 by default). Then it is removed for good.

**Retention** is off until configured. `RETENTION_PROMPT_DAYS` erases request text and proposals
from finished runs but keeps who, when and token counts. `RETENTION_AUDIT_DAYS` removes old events.

**Model data policy.** A project without a classification is treated like a confidential one: no
remote model. A model's own suggestion does not count until a person confirms it.

**Screening the specification.** Every string in it is scanned when a run starts. Findings are
shown with their location, the model gets a security note, and proposals that repeat the text
start as Reject. Specification text is quoted so that it cannot close its block early.

## Consequences

- **Behaviour change:** with a remote model, discovery on a new project asks for a classification.
- Each transaction costs one extra short statement.
- Audit details include project names and change summaries. They survive deletion; set
  `RETENTION_AUDIT_DAYS` if that is a problem.
- A database superuser can still disable triggers and policies. Ship logs and backups elsewhere.
- Screening stays lexical and advisory. It misses paraphrased and non-English injections.
