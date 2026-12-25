# ADR-0026: Release checks, signed images and a form editor

- Status: Accepted · Date: 2026-12-24

## Context

The specification, the source of everything the workspace produces, could be edited only as JSON.
Nothing showed how the system behaves under load or when a worker dies. There was no static
analysis, no record of what a release contains, and no way to check where an image came from.

## Decision

- **The form editor is built from the specification's JSON Schema**, so a new property gets a control
  without new code, and a test fails if a section has no place. JSON stays available; both views edit
  the same draft.
- **Editing something confirmed makes it a proposal again.** Confirming is always a separate act.
- **A load test runs on every change** with 15 people in five organizations, and kills a worker
  half-way. It fails on a server error, a slow p95, a lost or doubled save, or an AI run that does not
  finish. Its time limits are loose, because CI machines vary.
- **Floors, not targets,** for test coverage and for the size of the first download.
- **CodeQL** for Python, TypeScript and the workflows. **Image scans** fail on high or critical
  vulnerabilities that have a fix.
- **Releases are tags on `main` whose CI passed.** The workflow publishes images by digest with an
  SBOM and signs both with GitHub's keyless attestations, so there is no signing key to lose.
- Weekly dependency updates, except for the toolchains of generated apps: those are part of a
  generator version and change with it.

## Consequences

- A new vulnerability with a fix can turn an unrelated pull request red. That is intended.
- The load test proves behaviour, not capacity. Measure capacity on your own hardware.
