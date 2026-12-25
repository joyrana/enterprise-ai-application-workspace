"""Phase 4: the documented backup and restore procedure, rehearsed on every test run."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine, make_url

from .conftest import APP_ROLE, REPO_ROOT

pytestmark = pytest.mark.db


def _usable_pg_tools(engine: Engine) -> bool:
    if not shutil.which("pg_dump") or not shutil.which("psql"):
        return False
    with engine.connect() as conn:
        server = int(conn.scalar(text("SHOW server_version_num"))) // 10_000
    version = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True, check=True).stdout
    found = re.search(r"(\d+)", version)
    return found is not None and int(found.group(1)) >= server


def _libpq(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def test_backup_and_restore(client: TestClient, admin_engine: Engine, tmp_path: Path) -> None:
    if not _usable_pg_tools(admin_engine):
        pytest.skip("pg_dump for this server version is not installed")
    pid = client.post("/api/v1/projects", json={"name": "Kept"}).json()["id"]
    scripts = REPO_ROOT / "scripts" / "ops"

    backup = subprocess.run(
        [scripts / "backup.sh", tmp_path],
        env=os.environ | {"BACKUP_DATABASE_URL": _libpq(admin_engine.url)},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    name = f"{admin_engine.url.database}_restored"
    admin = create_engine(admin_engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    target = make_url(admin_engine.url).set(database=name)
    env = os.environ | {"RESTORE_DATABASE_URL": _libpq(target), "APP_ROLE": APP_ROLE, "PYTHON": sys.executable}
    env["APP_ENV"] = "test"
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        restore = [scripts / "restore.sh", backup]
        first = subprocess.run(restore, env=env, capture_output=True, text=True, check=False)
        assert first.returncode == 0, first.stderr
        assert json.loads(first.stdout.splitlines()[-1]) == {"projects": 1, "revisions": 1, "problems": []}
        restored = create_engine(target)
        with restored.connect() as conn:
            assert str(conn.scalar(text("SELECT id FROM projects"))) == pid
            forced = "SELECT bool_and(relforcerowsecurity) FROM pg_class WHERE relname IN ('projects', 'audit_events')"
            assert conn.scalar(text(forced)) is True
        restored.dispose()
        # A second restore over live data is refused.
        assert subprocess.run(restore, env=env, capture_output=True, check=False).returncode == 1
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
