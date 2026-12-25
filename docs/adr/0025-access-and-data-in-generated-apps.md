# ADR-0025: Access rules, sign-in and data safety in generated apps

- Status: Accepted · Date: 2026-12-24 · Extends ADR-0014 and ADR-0017

## Context

Generated apps ignored the specification's access rules. They had no sign-in, stored money as
floating-point numbers, overwrote each other's changes, loaded every record at once, and kept only
the name of an uploaded file. The Angular apps could not edit, delete or use a backend at all.

## Decision

- **Access rules become code.** A resource that any rule names is closed: only the roles its rules
  list may act on it. The rules drive navigation, screens, forms and row actions, and
  `x-required-roles` in the generated `api/openapi.json`.
- **The backend decides.** Hiding a button protects nothing, so the contract states the roles for
  every operation, and the browser tests repeat each hidden call against a backend that enforces them.
- **A rule that cannot be carried out exactly is not softened.** This applies to rules with a
  free-text condition, or for something that is not one entity or screen. The permission is left
  out. If someone confirmed the rule, generation stops until it is changed.
- **Business rules stay warnings**, even when confirmed. They are free text and none can be generated,
  so stopping would make every specification that has one unusable.
- **Sign-in** uses OpenID Connect (authorization code with PKCE). Tokens stay in memory.
- **`config.json` is read at start**, so one build works in every environment. It replaces
  `VITE_DATA_API_URL`. An app with access rules and a backend but no sign-in refuses to start.
- **Money is exact decimal text** in forms, storage and the contract.
- **Every record has a version.** Updates and deletes send it in `If-Match`; a stale one gets 412.
- Lists are paged, sorted and searched by the store. Files are uploaded and downloaded.
- **One core for both frameworks**: stores, paging, money, sign-in and access are the same files in
  React and Angular apps. Each framework adds only its own components.
- Every app has a lockfile, and tests for its data layer and its full access table.
- The isolated runner builds Angular too, and runs the app's tests before building.

## Consequences

- The backend contract changed: lists answer a page, writes use `<Entity>Input`, and updates need
  `If-Match`. A backend written for generator 0.6 needs these changes.
- Without a backend the app is a preview: roles are chosen, not proven, and it says so.
- Reference fields list at most 1,000 records.
- Access rules apply to whole records. Rules per field or per owner need a person to write them.
