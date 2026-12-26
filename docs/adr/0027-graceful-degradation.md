# ADR-0027: Limits on waiting, and tests against real infrastructure

- Status: Accepted · Date: 2026-12-26

## Context

A second review probed the merged system instead of reading it. It held up against hostile input:
18,610 generated requests caused no server error. It did not degrade well when something it depends
on was slow or gone. A blocked table made requests hang for as long as the block lasted. A stopped
database answered 500. While the identity provider was slow, everyone waited, including people whose
signing key was already known.

Sign-in had only been tested with a stand-in, and gVisor had never been run.

## Decision

- **Every transaction has time limits**, set together with the tenant: 15 s per statement and 5 s per
  lock in the API, longer for workers, and longest for upkeep. They are set per transaction, so
  they also work behind a connection pooler.
- **A database that is away or busy answers 503 with `Retry-After`.** Nothing was committed, so
  trying again is safe.
- **Migrations give up after waiting 10 s for a table**, and the job tries again. Otherwise every
  later query on that table would queue behind the migration.
- **Signing keys refresh in the background.** A request waits for the provider only when its key is
  unknown, and then for 3 s at most.
- **Database errors never contain values**, because they are logged.
- **Workflows outlive their definitions.** After an upgrade that changes a workflow's steps, earlier
  ones stay readable and end with an explanation.
- **CI uses the real thing where it can:** Keycloak, gVisor, and a fuzzer that sends requests to
  every operation of the API's own contract.

## Consequences

- A query that needs more than 15 s in the API fails. None does today; the load test would show it.
- The Keycloak and gVisor downloads make CI depend on two more hosts.
- Compose needs version 2.17 or later, because the web app restarts when the API is replaced.
