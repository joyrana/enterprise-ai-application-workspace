# Contributing

Follow the [quick start](README.md#quick-start) first. Work on a branch and open a pull request;
nothing is pushed to `main` directly.

## Before you open a pull request

```bash
uv run ruff format . && uv run ruff check .
uv run pytest                                   # needs PostgreSQL; REQUIRE_DB=1 makes that explicit
uv run python -m workspace_api.export --out contracts
(cd apps/workspace-web && npm run gen:api && npm run format && npm run lint && npm run typecheck && npm test)
```

Use Python 3.12, like CI: other versions export slightly different contracts.

## Rules that keep the project trustworthy

- **A project route needs a role.** Add it to the matrix in `services/api/tests/test_access.py`.
- **A table needs row-level security.** `test_data_protection.py` fails without it.
- **A migration must work with the running version.** Pods of both versions serve requests during an
  upgrade. Add first, remove in a later release, and update `SCHEMA_REVISION`.
- **Generated output changes with a generator version.** Projects are upgraded by merging, and that
  only works if a version always produces the same files.
- **Generator dependencies change together.** Edit both `toolchain.json` and `toolchains/<name>`, push
  a commit with `[regen]` in its message, and bump the generator version.
- **Specification text never becomes code.** It is only ever printed as an escaped string literal.
- **Claims need evidence.** `docs/status.md` names the test behind each one.

Decisions that others will have to live with get an [ADR](docs/adr/README.md).

## Release

1. Merge to `main` and wait for CI.
2. Tag it: `git tag v1.2.0 && git push origin v1.2.0`.
3. The release workflow publishes signed images and drafts a release. Review it and publish.
4. Deploy the digests from the release notes ([how to deploy](docs/operations/deploy.md)).
