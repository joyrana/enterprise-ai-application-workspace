"""Verifies access tokens from an OpenID Connect provider (``AUTH_MODE=oidc``, ADR-0021)."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from .auth import KNOWN_ROLES, TENANT_ID, USER_ID, Principal
from .errors import AuthUnavailable, Forbidden, Unauthenticated

log = logging.getLogger("workspace_api.oidc")

#: Asymmetric only. ``none`` and shared-secret algorithms would let a client mint tokens.
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512")
KEY_LIFETIME_S = 3600.0
#: An unknown key id triggers a refresh at most this often, so junk tokens cannot flood the provider.
MIN_REFRESH_S = 30.0
OUTAGE_RETRY_S = 5.0
#: Tokens with unknown keys wait this long for a refresh that is under way, so junk cannot hold every thread.
UNKNOWN_KEY_WAIT_S = 3.0
PROVIDER_ERRORS = (httpx.HTTPError, json.JSONDecodeError, KeyError, ValueError, TypeError, jwt.PyJWTError)
_LOCAL = re.compile(r"^http://(localhost|127\.0\.0\.1|\[::1\]|[a-z0-9-]+\.localhost)(:\d+)?(/|$)")


def is_secure_url(url: str, *, allow_local_http: bool) -> bool:
    return url.startswith("https://") or (allow_local_http and _LOCAL.match(url) is not None)


@dataclass(frozen=True)
class OidcSettings:
    issuer: str
    audience: str
    tenant_claim: str = "tenant"
    user_claim: str = "sub"
    roles_claim: str = "roles"
    #: Provider role or group name -> workspace role.
    role_map: dict[str, str] = field(default_factory=dict)
    #: Public client the web app signs in with (authorization code + PKCE, no secret).
    web_client_id: str = ""
    web_scope: str = "openid profile"


Fetch = Callable[[str], Any]


def _fetch(url: str) -> Any:
    response = httpx.get(url, timeout=5, follow_redirects=False)
    response.raise_for_status()
    return response.json()


def _claim(claims: dict[str, Any], path: str) -> Any:
    """A claim by name, or by dotted path for nested ones such as ``realm_access.roles``."""
    if path in claims:
        return claims[path]
    value: Any = claims
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


class OidcVerifier:
    def __init__(
        self,
        settings: OidcSettings,
        *,
        allow_local_http: bool = False,
        fetch: Fetch = _fetch,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._local = allow_local_http
        self._fetch = fetch
        self._clock = clock
        #: Held while asking the provider. Never needed to use a key that is already known.
        self._refreshing = threading.Lock()
        self._keys: dict[str, jwt.PyJWK] = {}
        self._loaded_at = float("-inf")
        self._tried_at = float("-inf")

    def _load(self) -> None:
        base = self.settings.issuer.rstrip("/")
        document = self._fetch(f"{base}/.well-known/openid-configuration")
        if document.get("issuer") != self.settings.issuer:
            raise ValueError("the provider's issuer does not match OIDC_ISSUER")
        jwks_uri = str(document["jwks_uri"])
        if not is_secure_url(jwks_uri, allow_local_http=self._local):
            raise ValueError("the provider's jwks_uri is not https")
        keys: dict[str, jwt.PyJWK] = {}
        for raw in self._fetch(jwks_uri)["keys"]:
            if raw.get("kid") and raw.get("use", "sig") == "sig" and raw.get("kty") in ("RSA", "EC"):
                keys[str(raw["kid"])] = jwt.PyJWK(raw)
        self._keys = keys
        self._loaded_at = self._clock()

    def _key(self, kid: str) -> jwt.PyJWK:
        known = self._keys.get(kid)
        if known is not None:
            now = self._clock()
            due = now - self._loaded_at >= KEY_LIFETIME_S and now - self._tried_at >= MIN_REFRESH_S
            if due and self._refreshing.acquire(blocking=False):
                # One request starts the refresh. Nobody waits for a slow provider.
                threading.Thread(target=self._refresh_in_background, name="oidc-keys", daemon=True).start()
            return known
        if not self._refreshing.acquire(timeout=UNKNOWN_KEY_WAIT_S):
            raise AuthUnavailable("The identity provider is slow to answer. Try again shortly.")
        try:
            now = self._clock()
            if kid not in self._keys and now - self._tried_at >= MIN_REFRESH_S:
                self._tried_at = now
                try:
                    self._load()
                except PROVIDER_ERRORS as exc:
                    # Without any key nobody can sign in, so try again sooner, but not per request.
                    if not self._keys:
                        self._tried_at = now - MIN_REFRESH_S + OUTAGE_RETRY_S
                    raise AuthUnavailable("The identity provider cannot be reached. Try again shortly.") from exc
            if not self._keys:
                raise AuthUnavailable("The identity provider cannot be reached. Try again shortly.")
            if kid not in self._keys:
                raise Unauthenticated("The access token was signed with an unknown key.")
            return self._keys[kid]
        finally:
            self._refreshing.release()

    def _refresh_in_background(self) -> None:
        try:
            if self._clock() - self._tried_at >= MIN_REFRESH_S:
                self._tried_at = self._clock()
                self._load()
        except PROVIDER_ERRORS as exc:
            # Known keys keep working through a provider outage.
            log.warning("identity provider keys not refreshed", extra={"cause": type(exc).__name__})
        finally:
            self._refreshing.release()

    def verify(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise Unauthenticated("The access token is not valid.") from exc
        algorithm, kid = header.get("alg"), header.get("kid")
        if algorithm not in ALGORITHMS or not isinstance(kid, str):
            raise Unauthenticated("The access token is not valid.")
        key = self._key(kid)
        try:
            claims = jwt.decode(
                token,
                key=key.key,
                algorithms=[algorithm],
                audience=self.settings.audience,
                issuer=self.settings.issuer,
                leeway=30,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise Unauthenticated("The access token has expired. Sign in again.") from exc
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise Unauthenticated("The access token is not valid.") from exc
        return self._principal(claims)

    def _principal(self, claims: dict[str, Any]) -> Principal:
        user = _claim(claims, self.settings.user_claim)
        tenant = _claim(claims, self.settings.tenant_claim)
        if not isinstance(user, str) or not USER_ID.fullmatch(user):
            raise Forbidden(f"The access token has no usable '{self.settings.user_claim}' claim.")
        if not isinstance(tenant, str) or not TENANT_ID.fullmatch(tenant):
            raise Forbidden("Your account is not assigned to an organization in this workspace.")
        raw = _claim(claims, self.settings.roles_claim)
        names = raw.split() if isinstance(raw, str) else [r for r in raw or [] if isinstance(r, str)]
        roles = frozenset(self.settings.role_map.get(name, "") for name in names) & KNOWN_ROLES
        return Principal(tenant_id=tenant, user_id=user, roles=roles)
