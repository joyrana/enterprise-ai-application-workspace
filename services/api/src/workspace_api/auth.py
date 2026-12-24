"""Authentication boundary: turns a request into a :class:`Principal`.

- ``AUTH_MODE=oidc`` verifies a bearer token from the organization's identity provider
  (``oidc.py``). Identity headers are ignored.
- ``AUTH_MODE=dev`` trusts the ``X-Dev-*`` headers. It is explicitly *not* secure and is refused
  at startup when ``APP_ENV=production`` (see ``config.py``).

Everything downstream depends only on :class:`Principal`. What a principal may do in a project
is decided in ``access.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import AuthMode
from .errors import Unauthenticated
from .ratelimit import route_cost

TENANT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
#: ``|`` appears in the subject of several providers (for example ``auth0|...``).
USER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@|:+-]{0,127}$")
_ROLE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
#: Organization-wide roles. The identity provider's roles or groups map onto these (OIDC_ROLE_MAP).
KNOWN_ROLES = frozenset({"org-admin"})

_bearer = HTTPBearer(auto_error=False, description="Access token from the organization's identity provider.")


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    user_id: str
    roles: frozenset[str] = frozenset()
    #: Set only by workers, which act on work an authorized person already requested.
    system: bool = False

    def has_role(self, role: str) -> bool:
        return role in self.roles


def _dev_principal(tenant: str | None, user: str | None, roles_header: str | None) -> Principal:
    if not tenant or not user:
        raise Unauthenticated("Send X-Dev-Tenant and X-Dev-User headers (development auth mode).")
    if not TENANT_ID.fullmatch(tenant):
        raise Unauthenticated("X-Dev-Tenant must be lowercase letters, digits and hyphens (max 63).")
    if not USER_ID.fullmatch(user):
        raise Unauthenticated("X-Dev-User contains unsupported characters.")
    roles = frozenset(r.strip() for r in (roles_header or "").split(",") if r.strip())
    if any(not _ROLE.fullmatch(r) for r in roles):
        raise Unauthenticated("X-Dev-Roles must be comma-separated lowercase role names.")
    return Principal(tenant_id=tenant, user_id=user, roles=roles & KNOWN_ROLES)


def current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    x_dev_tenant: Annotated[str | None, Header(description="Development only: tenant identifier.")] = None,
    x_dev_user: Annotated[str | None, Header(description="Development only: user identifier.")] = None,
    x_dev_roles: Annotated[
        str | None, Header(description="Development only: comma-separated roles, e.g. 'org-admin'.")
    ] = None,
) -> Principal:
    if request.app.state.settings.auth_mode is AuthMode.OIDC:
        if credentials is None:
            raise Unauthenticated("Sign in to continue.")
        principal: Principal = request.app.state.oidc.verify(credentials.credentials)
    else:
        principal = _dev_principal(x_dev_tenant, x_dev_user, x_dev_roles)
    path = getattr(request.scope.get("route"), "path", "")
    request.app.state.limiter.check(principal.tenant_id, principal.user_id, route_cost(path))
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
