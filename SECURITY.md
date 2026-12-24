# Security

## Report a vulnerability

Please report it privately, not in an issue: open the repository's **Security** tab and choose
**Report a vulnerability**. Say what an attacker could do, how to reproduce it and which version you
tested.

## Supported versions

Only the latest release gets security fixes.

## What helps you judge a report

- The [threat model](docs/security/threat-model.md) lists the trust boundaries, the controls and the
  remaining risks.
- `AUTH_MODE=dev` trusts request headers by design and refuses to start in production.
- Generated apps show only what a role may do. Their backend has to enforce the same rules
  ([ADR-0025](docs/adr/0025-access-and-data-in-generated-apps.md)).

## Check a release

Release images carry a signed record of how they were built and what they contain:

```bash
gh attestation verify oci://ghcr.io/joyrana/enterprise-ai-application-workspace/api@sha256:... \
  --repo joyrana/enterprise-ai-application-workspace
```
