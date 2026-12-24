"""Runtime configuration, read once from environment variables.

Secrets (the database password) arrive only through ``DATABASE_URL`` and are
never logged: ``Settings.__repr__`` redacts them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .oidc import OidcSettings


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class AuthMode(StrEnum):
    #: Verifies bearer tokens from an OpenID Connect provider.
    OIDC = "oidc"
    #: Trusts X-Dev-Tenant / X-Dev-User headers. Local development and tests only.
    DEV = "dev"


class RunExecution(StrEnum):
    #: Queued AI runs are executed by ``python -m workspace_api.run_worker`` (ADR-0020).
    WORKER = "worker"
    #: The API executes runs itself after responding. Simple, but a restart loses running work.
    INLINE = "inline"


class ConfigError(RuntimeError):
    pass


#: Settings that may be given as a file instead, the way Docker and Kubernetes mount secrets.
SECRET_SETTINGS = ("DATABASE_URL", "MODEL_API_KEY", "HF_TOKEN")


def resolve_secrets(env: Mapping[str, str]) -> dict[str, str]:
    """Replace ``NAME_FILE=/path`` with ``NAME=<contents of the file>``."""
    source = dict(env)
    for name in SECRET_SETTINGS:
        path = source.pop(f"{name}_FILE", "").strip()
        if not path:
            continue
        if source.get(name):
            raise ConfigError(f"set {name} or {name}_FILE, not both")
        try:
            source[name] = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"{name}_FILE cannot be read: {exc.strerror}") from None
    return source


def _redact_url(url: str) -> str:
    if "@" not in url or "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host = rest.rsplit("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}"


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    environment: Environment = Environment.DEVELOPMENT
    #: None for processes that serve no requests (workers).
    auth_mode: AuthMode | None = AuthMode.DEV
    cors_origins: tuple[str, ...] = ()
    max_body_bytes: int = 1_048_576
    log_level: str = "INFO"
    run_execution: RunExecution = RunExecution.INLINE
    oidc: OidcSettings | None = None
    #: Interactive API docs and the OpenAPI document. Off in production unless asked for.
    api_docs: bool = True
    #: AI tokens a tenant may use per day (UTC). 0: no limit.
    daily_token_limit: int = 5_000_000
    #: Requests per person and minute, per API process. 0: no limit.
    rate_limit_per_minute: int = 600

    def __post_init__(self) -> None:
        if not self.database_url.startswith("postgresql"):
            raise ConfigError("DATABASE_URL must be a PostgreSQL URL (postgresql+psycopg://...)")
        production = self.environment is Environment.PRODUCTION
        if self.auth_mode is AuthMode.DEV and production:
            raise ConfigError(
                "AUTH_MODE=dev trusts client-supplied identity headers and is refused when APP_ENV=production. "
                "Configure a real identity provider before deploying."
            )
        if (self.auth_mode is AuthMode.OIDC) != (self.oidc is not None):
            raise ConfigError("AUTH_MODE=oidc needs OIDC_ISSUER and OIDC_AUDIENCE")
        if self.run_execution is RunExecution.INLINE and production:
            raise ConfigError("RUN_EXECUTION=inline loses running work on restart and is refused in production")
        if self.daily_token_limit < 0 or self.rate_limit_per_minute < 0:
            raise ConfigError("TENANT_DAILY_TOKEN_LIMIT and RATE_LIMIT_PER_MINUTE must not be negative")
        if self.max_body_bytes < 1024:
            raise ConfigError("MAX_BODY_BYTES must be at least 1024")
        if "*" in self.cors_origins:
            raise ConfigError("CORS_ORIGINS must list explicit origins; '*' is not allowed")

    def __repr__(self) -> str:
        return (
            f"Settings(database_url={_redact_url(self.database_url)!r}, environment={self.environment.value!r}, "
            f"auth_mode={self.auth_mode.value if self.auth_mode else None!r}, cors_origins={self.cors_origins!r}, "
            f"max_body_bytes={self.max_body_bytes})"
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, *, serves_requests: bool = True) -> Settings:
        """Read the environment. ``APP_ENV`` and, for the API, ``AUTH_MODE`` have no default:
        a forgotten variable must stop the process, not silently switch protection off."""
        source = resolve_secrets(os.environ if env is None else env)
        url = source.get("DATABASE_URL")
        if not url:
            raise ConfigError("DATABASE_URL is required (see .env.example)")
        if not source.get("APP_ENV"):
            raise ConfigError("APP_ENV is required: development, test or production")
        if serves_requests and not source.get("AUTH_MODE"):
            raise ConfigError("AUTH_MODE is required: oidc, or dev for local development")
        try:
            environment = Environment(source["APP_ENV"])
            auth_mode = AuthMode(source["AUTH_MODE"]) if serves_requests else None
            default_execution = "worker" if environment is Environment.PRODUCTION else "inline"
            run_execution = RunExecution(source.get("RUN_EXECUTION") or default_execution)
            daily_token_limit = int(source.get("TENANT_DAILY_TOKEN_LIMIT") or 5_000_000)
            rate_limit = int(source.get("RATE_LIMIT_PER_MINUTE") or 600)
            max_body = int(source.get("MAX_BODY_BYTES", "1048576"))
        except ValueError as exc:
            raise ConfigError(f"invalid configuration: {exc}") from exc
        origins = tuple(o.strip() for o in source.get("CORS_ORIGINS", "").split(",") if o.strip())
        oidc = _oidc_from_env(source, environment) if auth_mode is AuthMode.OIDC else None
        return cls(
            database_url=url,
            environment=environment,
            auth_mode=auth_mode,
            cors_origins=origins,
            max_body_bytes=max_body,
            log_level=source.get("LOG_LEVEL", "INFO").upper(),
            run_execution=run_execution,
            oidc=oidc,
            daily_token_limit=daily_token_limit,
            rate_limit_per_minute=rate_limit,
            api_docs=(source.get("API_DOCS") or str(environment is not Environment.PRODUCTION)).lower() == "true",
        )


def _oidc_from_env(source: dict[str, str], environment: Environment) -> OidcSettings:
    from .oidc import OidcSettings, is_secure_url

    issuer, audience = source.get("OIDC_ISSUER", "").strip(), source.get("OIDC_AUDIENCE", "").strip()
    if not issuer or not audience:
        raise ConfigError("AUTH_MODE=oidc needs OIDC_ISSUER and OIDC_AUDIENCE")
    if not is_secure_url(issuer, allow_local_http=environment is not Environment.PRODUCTION):
        raise ConfigError("OIDC_ISSUER must be an https URL")
    role_map: dict[str, str] = {}
    for pair in filter(None, (p.strip() for p in source.get("OIDC_ROLE_MAP", "org-admin=org-admin").split(","))):
        name, separator, role = pair.rpartition("=")
        if not separator or role.strip() != "org-admin":
            raise ConfigError("OIDC_ROLE_MAP must look like 'provider-group=org-admin,other-group=org-admin'")
        role_map[name.strip()] = role.strip()
    return OidcSettings(
        issuer=issuer,
        audience=audience,
        tenant_claim=source.get("OIDC_TENANT_CLAIM") or "tenant",
        user_claim=source.get("OIDC_USER_CLAIM") or "sub",
        roles_claim=source.get("OIDC_ROLES_CLAIM") or "roles",
        role_map=role_map,
        web_client_id=source.get("OIDC_WEB_CLIENT_ID", "").strip(),
        web_scope=source.get("OIDC_WEB_SCOPE") or "openid profile",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()
