"""Phase 5: what a deployment relies on (ADR-0023)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from workspace_api.config import ConfigError, Settings, resolve_secrets

BASE = {"APP_ENV": "test", "AUTH_MODE": "dev"}


def test_secrets_can_be_mounted_as_files(tmp_path: Path) -> None:
    secret = tmp_path / "url"
    secret.write_text("postgresql+psycopg://a:b@c/d\n")
    assert Settings.from_env(BASE | {"DATABASE_URL_FILE": str(secret)}).database_url.endswith("@c/d")
    with pytest.raises(ConfigError, match="not both"):
        resolve_secrets({"HF_TOKEN": "x", "HF_TOKEN_FILE": str(secret)})
    with pytest.raises(ConfigError, match="cannot be read"):
        resolve_secrets({"HF_TOKEN_FILE": str(tmp_path / "missing")})


def test_api_docs_are_off_in_production_by_default() -> None:
    env = {"DATABASE_URL": "postgresql+psycopg://a@b/c"}
    oidc = {"AUTH_MODE": "oidc", "OIDC_ISSUER": "https://login.example.com", "OIDC_AUDIENCE": "a"}
    production = env | oidc | {"APP_ENV": "production"}
    assert Settings.from_env(env | BASE).api_docs is True
    assert Settings.from_env(production).api_docs is False
    assert Settings.from_env(production | {"API_DOCS": "true"}).api_docs is True


@pytest.mark.db
def test_readiness_follows_the_schema(app: FastAPI, admin_engine: Engine, client: TestClient) -> None:
    def ready_at(version: str) -> int:
        with admin_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": version})
        return client.get("/readyz").status_code

    with admin_engine.connect() as conn:
        head = str(conn.scalar(text("SELECT version_num FROM alembic_version")))
    try:
        assert ready_at("0001_initial") == 503
        assert ready_at("9999_from_the_next_release") == 200  # rolling upgrade: the old version keeps serving
    finally:
        assert ready_at(head) == 200
