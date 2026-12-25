# ADR-0021: OpenID Connect sign-in and project roles

- Status: Accepted · Date: 2026-12-24

## Context

Identity came from request headers, so no deployment could be exposed. Every member of a tenant
could edit and confirm anything in every project. ADR-0004 kept the authentication boundary
replaceable and deferred roles.

## Decision

**Sign-in.** `AUTH_MODE=oidc` verifies bearer tokens from any OpenID Connect provider:

- Signature against the provider's published keys, asymmetric algorithms only; issuer, audience
  and expiry are required. Keys are cached, refreshed on rotation, and keep working through a
  provider outage. Unknown key ids cannot trigger more than one refresh per 30 s.
- Claims for tenant, user and roles are configurable. `OIDC_ROLE_MAP` maps provider groups onto
  `org-admin`, the only organization-wide role.
- The web app uses authorization code + PKCE as a public client. Tokens stay in memory.
- `APP_ENV` and `AUTH_MODE` have no default. A forgotten variable stops the process instead of
  switching protection off. In OIDC mode, identity headers are ignored.

**Project roles.** Each includes the ones before it:

| Role | May |
|---|---|
| viewer | read the project |
| editor | edit the specification, start AI runs and builds, accept proposals |
| approver | confirm facts and requirements |
| admin | manage members |

- The creator becomes admin. Organization admins are admins everywhere.
- Others get the organization's `default_project_role` (`none`, `viewer`, `editor` or `approver`;
  initially `viewer`). With `none`, projects are invisible to non-members and answer 404.
- **Behaviour change:** before, every tenant member could edit every project. To keep that, set
  `default_project_role` to `approver`.

**Confirming is controlled by the server.** `status: confirmed` protects a fact from later AI
runs, so a save that adds, changes, downgrades or removes something confirmed needs an approver,
and the server writes `confirmed_by`. With `require_second_approver` on, nobody can confirm what
they wrote or requested.

## Consequences

- `test_access.py` lists the weakest role for every project route and fails if a route is missing.
- The tenant must be a claim in the token. Providers without one need a claim mapping.
- Removing someone at the provider takes effect when their access token expires, so tokens should
  be short-lived.
- User ids are shown as the provider sends them. `OIDC_USER_CLAIM=email` reads better but changes
  if a person's address changes; `sub` is stable.
