"""Phase 3: bearer tokens from an identity provider (AUTH_MODE=oidc, ADR-0021)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from workspace_api.app import create_app
from workspace_api.config import AuthMode, ConfigError, Environment, RunExecution, Settings
from workspace_api.errors import AuthUnavailable, Forbidden, Unauthenticated
from workspace_api.oidc import OidcSettings, OidcVerifier

ISSUER = "https://login.example.com/realms/acme"
OIDC = OidcSettings(
    issuer=ISSUER, audience="workspace-api", roles_claim="realm_access.roles", role_map={"admins": "org-admin"}
)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return raw | {"kid": kid, "use": "sig"}


class Provider:
    def __init__(self) -> None:
        self.keys = [jwk(KEY, "k1")]
        self.issuer = ISSUER
        self.down = False
        self.fetches = 0

    def fetch(self, url: str) -> Any:
        self.fetches += 1
        if self.down:
            raise httpx.ConnectError("down")
        if url.endswith("/.well-known/openid-configuration"):
            return {"issuer": self.issuer, "jwks_uri": f"{ISSUER}/keys"}
        return {"keys": self.keys}


def token(key: Any = KEY, kid: str = "k1", alg: str = "RS256", **claims: Any) -> str:
    payload = {
        "iss": ISSUER,
        "aud": "workspace-api",
        "exp": int(time.time()) + 300,
        "sub": "user-1",
        "tenant": "acme",
        "realm_access": {"roles": ["admins", "unmapped"]},
    }
    payload |= claims
    return jwt.encode({k: v for k, v in payload.items() if v is not None}, key, algorithm=alg, headers={"kid": kid})


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def clock() -> list[float]:
    return [1000.0]


@pytest.fixture
def verifier(provider: Provider, clock: list[float]) -> OidcVerifier:
    return OidcVerifier(OIDC, fetch=provider.fetch, clock=lambda: clock[0])


def test_a_valid_token_becomes_a_principal(verifier: OidcVerifier) -> None:
    principal = verifier.verify(token())
    assert (principal.tenant_id, principal.user_id, principal.roles) == ("acme", "user-1", {"org-admin"})
    assert principal.system is False


@pytest.mark.parametrize(
    "make",
    [
        lambda: "garbage",
        lambda: token(exp=int(time.time()) - 3600),
        lambda: token(exp=None),
        lambda: token(aud="another-api"),
        lambda: token(aud=None),
        lambda: token(iss="https://evil.example.com"),
        lambda: token(key=OTHER_KEY),
        lambda: token(kid="unknown"),
        lambda: token(key="shared-secret-shared-secret-shared-secret", alg="HS256"),
        lambda: jwt.encode({"sub": "user-1"}, None, algorithm="none", headers={"kid": "k1"}),
    ],
)
def test_bad_tokens_are_refused(verifier: OidcVerifier, make: Callable[[], str]) -> None:
    with pytest.raises(Unauthenticated):
        verifier.verify(make())


@pytest.mark.parametrize("claims", [{"tenant": None}, {"tenant": "../x"}, {"sub": None}, {"sub": "a b"}])
def test_people_without_a_workspace_identity_are_refused(verifier: OidcVerifier, claims: dict[str, Any]) -> None:
    with pytest.raises(Forbidden):
        verifier.verify(token(**claims))


def test_keys_rotate_and_junk_does_not_flood_the_provider(
    verifier: OidcVerifier, provider: Provider, clock: list[float]
) -> None:
    verifier.verify(token())
    fetched = provider.fetches
    for i in range(20):
        with pytest.raises(Unauthenticated):
            verifier.verify(token(kid=f"junk-{i}"))
    assert provider.fetches == fetched
    provider.keys = [jwk(OTHER_KEY, "k2")]
    clock[0] += 31
    assert verifier.verify(token(key=OTHER_KEY, kid="k2")).user_id == "user-1"


def test_known_keys_survive_a_provider_outage(verifier: OidcVerifier, provider: Provider, clock: list[float]) -> None:
    verifier.verify(token())
    provider.down = True
    clock[0] += 7200
    assert verifier.verify(token()).user_id == "user-1"


def test_nobody_waits_for_a_slow_provider_when_their_key_is_known(
    verifier: OidcVerifier, provider: Provider, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    verifier.verify(token())
    answer, asked, fetch = threading.Event(), threading.Event(), verifier._fetch
    calls: list[str] = []

    def slow(url: str) -> Any:
        calls.append(url)
        asked.set()
        answer.wait(10)
        return fetch(url)

    monkeypatch.setattr(verifier, "_fetch", slow)
    monkeypatch.setattr("workspace_api.oidc.UNKNOWN_KEY_WAIT_S", 0.2)
    provider.keys = [jwk(KEY, "k1"), jwk(OTHER_KEY, "k2")]
    clock[0] += 7200
    started = time.monotonic()
    for _ in range(20):
        verifier.verify(token())
    assert asked.wait(2)
    # Junk with an unknown key gives up quickly instead of holding a thread per request.
    with pytest.raises(AuthUnavailable):
        verifier.verify(token(kid="junk"))
    assert time.monotonic() - started < 2
    assert len(calls) == 1
    answer.set()
    for _ in range(100):
        if "k2" in verifier._keys:
            break
        time.sleep(0.02)
    assert verifier.verify(token(key=OTHER_KEY, kid="k2")).user_id == "user-1"


def test_an_outage_at_startup_is_a_503_and_recovers(
    verifier: OidcVerifier, provider: Provider, clock: list[float]
) -> None:
    provider.down = True
    for _ in range(5):
        with pytest.raises(AuthUnavailable):
            verifier.verify(token())
    assert provider.fetches == 1
    provider.down = False
    clock[0] += 6
    assert verifier.verify(token()).user_id == "user-1"


def test_a_provider_with_another_issuer_is_not_trusted(verifier: OidcVerifier, provider: Provider) -> None:
    provider.issuer = "https://evil.example.com"
    with pytest.raises(AuthUnavailable):
        verifier.verify(token())


def test_production_ignores_identity_headers(provider: Provider) -> None:
    app = create_app(
        Settings(
            database_url="postgresql+psycopg://x@localhost/unused",
            environment=Environment.PRODUCTION,
            auth_mode=AuthMode.OIDC,
            run_execution=RunExecution.WORKER,
            oidc=OIDC,
        ),
        model_runtime=None,
    )
    app.state.oidc = OidcVerifier(OIDC, fetch=provider.fetch)
    forged = {"X-Dev-Tenant": "victim", "X-Dev-User": "root", "X-Dev-Roles": "org-admin"}
    with TestClient(app) as client:
        assert client.get("/api/v1/me", headers=forged).status_code == 401
        signed_in = client.get("/api/v1/me", headers=forged | {"Authorization": f"Bearer {token()}"})
        assert signed_in.json() == {"tenant_id": "acme", "user_id": "user-1", "roles": ["org-admin"]}
        assert client.get("/api/v1/auth/config").json()["mode"] == "oidc"


def test_oidc_configuration() -> None:
    env = {
        "DATABASE_URL": "postgresql+psycopg://x@y/z",
        "APP_ENV": "production",
        "AUTH_MODE": "oidc",
        "OIDC_ISSUER": ISSUER,
        "OIDC_AUDIENCE": "workspace-api",
        "OIDC_ROLE_MAP": "cn=admins,ou=x=org-admin",
    }
    with pytest.raises(ConfigError, match="OIDC_ROLE_MAP"):  # a comma separates entries
        Settings.from_env(env)
    settings = Settings.from_env(env | {"OIDC_ROLE_MAP": "Workspace Admins=org-admin"})
    assert settings.oidc is not None
    assert settings.oidc.role_map == {"Workspace Admins": "org-admin"}
    with pytest.raises(ConfigError, match="https"):
        Settings.from_env(env | {"OIDC_ROLE_MAP": "", "OIDC_ISSUER": "http://login.example.com"})
    with pytest.raises(ConfigError, match="OIDC_AUDIENCE"):
        Settings.from_env({k: v for k, v in env.items() if k != "OIDC_AUDIENCE"})
