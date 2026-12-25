"""Application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from skill_sdk import SkillRegistry
from workspace_skills import default_registry

from . import __version__
from .ai import ModelRuntime
from .config import AuthMode, Environment, Settings, get_settings
from .db import Database
from .errors import install_error_handlers
from .logs import configure_logging
from .middleware import RequestContextMiddleware
from .oidc import OidcVerifier
from .ratelimit import RateLimiter
from .routes import api, ops
from .telemetry import serve_metrics

_FROM_ENV: Any = object()


def _is_probe(scope: MutableMapping[str, Any]) -> bool:
    return scope.get("path") in ("/healthz", "/readyz")


def create_app(
    settings: Settings | None = None,
    *,
    model_runtime: ModelRuntime | None = _FROM_ENV,
    skill_registry: SkillRegistry | None = None,
) -> FastAPI:
    """Build the app. ``model_runtime`` defaults to the environment; pass None to disable AI explicitly."""
    settings = settings or get_settings()
    runtime = ModelRuntime.from_env() if model_runtime is _FROM_ENV else model_runtime
    configure_logging(settings.log_level)
    db = Database(
        settings.database_url, run_execution=settings.run_execution, daily_token_limit=settings.daily_token_limit
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop_metrics = serve_metrics(db)
        yield
        stop_metrics()
        db.dispose()

    app = FastAPI(
        title="Enterprise AI Application Workspace API",
        version=__version__,
        description=(
            "Projects, canonical application specifications and audit history. "
            "Send a bearer token from the configured identity provider. In development mode, send "
            "`X-Dev-Tenant` and `X-Dev-User` headers instead."
        ),
        lifespan=lifespan,
        # Spans per request. Not FastAPI's own logs: they can carry exception messages.
        telemetry={"metrics": False, "logs": False, "operation_spans": False, "exclude": _is_probe},
        docs_url="/docs" if settings.api_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.api_docs else None,
    )
    app.state.db = db
    app.state.settings = settings
    app.state.limiter = RateLimiter(settings.rate_limit_per_minute)
    if settings.oidc is not None:
        app.state.oidc = OidcVerifier(
            settings.oidc, allow_local_http=settings.environment is not Environment.PRODUCTION
        )
    app.state.model_runtime = runtime
    app.state.skill_registry = skill_registry or default_registry()
    install_error_handlers(app)
    if settings.cors_origins:
        identity = ["Authorization"]
        if settings.auth_mode is AuthMode.DEV:
            identity = ["X-Dev-Tenant", "X-Dev-User", "X-Dev-Roles"]
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Content-Type", "If-Match", "Idempotency-Key", "X-Request-Id", *identity],
            expose_headers=["ETag", "Location", "X-Request-Id", "X-Revision-Created"],
        )
    # Outermost: every response (including CORS preflight and errors) gets a request id and security headers.
    app.add_middleware(RequestContextMiddleware, max_body_bytes=settings.max_body_bytes)
    app.include_router(ops)
    app.include_router(api)
    return app
