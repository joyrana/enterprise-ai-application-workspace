"""Phase 2: work survives crashes, results are fenced, and limits hold under concurrency (ADR-0020)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from build_runner import BuildReport
from model_gateway import Capabilities, FakeProvider
from workspace_api import builds, leases, run_worker, runs
from workspace_api.ai import ModelRuntime
from workspace_api.config import ConfigError, RunExecution, Settings
from workspace_api.db import ALL_TENANTS, Database, WorkflowRun
from workspace_api.worker_loop import poll
from workspace_skills import default_registry

pytestmark = pytest.mark.db

ANSWER: dict[str, Any] = {"is_application_request": True, "objective": "Track laptops."}
REGISTRY = default_registry()


def fake_runtime(*replies: Any, block: threading.Event | None = None, entered: threading.Event | None = None) -> Any:
    class Provider(FakeProvider):
        def complete(self, *args: Any, **kwargs: Any) -> Any:
            if entered:
                entered.set()
            if block:
                block.wait(20)
            return super().complete(*args, **kwargs)

    provider = Provider(list(replies))
    return ModelRuntime("fake:m", "fake", "m", Capabilities(remote=False), lambda: provider)


@pytest.fixture
def queued(app: FastAPI, client: TestClient, database_url: str) -> Iterator[tuple[Database, str, str]]:
    """A deployment with workers, and one queued run: (worker database, project id, run id)."""
    app.state.model_runtime = fake_runtime()
    app.state.settings = Settings(database_url=database_url, run_execution=RunExecution.WORKER)
    db = Database(database_url, run_execution=RunExecution.WORKER)
    app.state.db.engine.dispose()
    app.state.db = db
    project = client.post("/api/v1/projects", json={"name": "Assets"}).json()["id"]
    run = client.post(f"/api/v1/projects/{project}/runs", json={"message": "Track laptops"})
    assert run.status_code == 202
    yield db, project, run.json()["id"]
    db.dispose()


def expire(db: Database, table: str = "workflow_runs") -> None:
    with db.new_session(ALL_TENANTS) as conn:
        conn.execute(text(f"UPDATE {table} SET lease_expires_at = now() - interval '1 second' WHERE status='running'"))
        conn.commit()


def test_the_api_only_queues_and_a_worker_executes(queued: Any, client: TestClient) -> None:
    db, project, run_id = queued
    url = f"/api/v1/projects/{project}/runs/{run_id}"
    assert client.get(url).json()["status"] == "queued"
    assert run_worker.step(db, "w1", fake_runtime(ANSWER), REGISTRY) is True
    assert client.get(url).json()["status"] == "succeeded"
    assert run_worker.step(db, "w1", fake_runtime(), REGISTRY) is False


def test_a_run_whose_worker_died_is_started_again(queued: Any, client: TestClient) -> None:
    db, project, run_id = queued
    with db.new_session(ALL_TENANTS) as session:
        assert runs.claim_next(session, "dies") is not None
        assert runs.claim_next(session, "too-early") is None  # the lease still protects it
    expire(db)
    assert run_worker.step(db, "w2", fake_runtime(ANSWER), REGISTRY) is True
    assert client.get(f"/api/v1/projects/{project}/runs/{run_id}").json()["status"] == "succeeded"


def test_a_late_result_never_overwrites_the_new_owner(queued: Any, client: TestClient) -> None:
    db, project, run_id = queued
    block, entered = threading.Event(), threading.Event()
    late = fake_runtime({**ANSWER, "objective": "LATE"}, block=block, entered=entered)
    slow = threading.Thread(target=run_worker.step, args=(db, "slow", late, REGISTRY))
    slow.start()
    assert entered.wait(10)
    expire(db)
    assert run_worker.step(db, "fast", fake_runtime(ANSWER), REGISTRY) is True
    block.set()
    slow.join(20)
    run = client.get(f"/api/v1/projects/{project}/runs/{run_id}").json()
    assert run["status"] == "succeeded"
    assert run["error"] is None
    assert "LATE" not in str(run["proposals"])


def test_repeated_crashes_fail_the_run_and_free_the_tenant(queued: Any, client: TestClient) -> None:
    db, project, run_id = queued
    for _ in range(runs.MAX_RUN_ATTEMPTS):
        with db.new_session(ALL_TENANTS) as session:
            assert runs.claim_next(session, "crashes") is not None
        expire(db)
    with db.new_session(ALL_TENANTS) as session:
        assert runs.claim_next(session, "w") is None
    # Starting a new run is what a user does next. It must not count the dead one.
    for _ in range(3):
        assert client.post(f"/api/v1/projects/{project}/runs", json={"message": "again"}).status_code == 202
    run = client.get(f"/api/v1/projects/{project}/runs/{run_id}").json()
    assert (run["status"], run["error"]["kind"]) == ("failed", "interrupted")


def test_the_active_limit_holds_under_parallel_starts(queued: Any, client: TestClient) -> None:
    db, project, _ = queued
    with db.new_session(ALL_TENANTS) as conn:
        conn.execute(text("DELETE FROM workflow_runs"))
        conn.commit()
    with ThreadPoolExecutor(8) as pool:
        codes = list(
            pool.map(
                lambda _: client.post(f"/api/v1/projects/{project}/runs", json={"message": "go"}).status_code, range(8)
            )
        )
    assert sorted(codes) == [202] * 3 + [429] * 5


def test_heartbeat_keeps_a_long_run(queued: Any) -> None:
    db, _, _ = queued
    with db.new_session(ALL_TENANTS) as session:
        claim = runs.claim_next(session, "w")
        assert claim is not None
    expire(db)
    with leases.heartbeat(db, WorkflowRun, claim, max_s=5, interval_s=0.05):
        time.sleep(0.4)
    with db.new_session(ALL_TENANTS) as session:
        assert runs.claim_next(session, "other") is None


def test_a_build_survives_its_worker_and_ignores_late_reports(
    app: FastAPI, client: TestClient, example_spec: dict[str, Any]
) -> None:
    project = client.post("/api/v1/projects", json={"name": "Build"}).json()["id"]
    client.put(f"/api/v1/projects/{project}/spec", json={"spec": example_spec}, headers={"If-Match": '"r1"'})
    build_id = client.post(f"/api/v1/projects/{project}/builds").json()["id"]
    db = app.state.db

    def overtaken(*_: Any) -> BuildReport:
        expire(db, "builds")
        builds.process_one(db, "r", builder=lambda *_: BuildReport(status="succeeded", image="r"), worker="second")
        return BuildReport(status="failed", image="r")

    builds.process_one(db, "r", builder=overtaken, worker="first")
    assert client.get(f"/api/v1/projects/{project}/builds/{build_id}").json()["status"] == "succeeded"


def test_the_loop_survives_errors_and_stops() -> None:
    stop, calls = threading.Event(), []

    def step() -> bool:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("database away")
        stop.set()
        return False

    poll(step, stop, idle_s=0.01)
    assert len(calls) == 2


def test_the_worker_process_outlives_an_unreachable_database_and_stops_on_sigterm(tmp_path: Path) -> None:
    env = os.environ | {
        "DATABASE_URL": "postgresql+psycopg://nobody@127.0.0.1:1/none",
        "MODEL_PROFILE": "ollama",
        "MODEL_ID": "m",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "workspace_api.run_worker", "--concurrency", "1"], env=env, stderr=subprocess.PIPE
    )
    try:
        assert process.stderr is not None
        for line in process.stderr:
            if b"worker step failed" in line:
                break
        assert process.poll() is None
        process.send_signal(signal.SIGTERM)
        assert process.wait(15) == 0
    finally:
        process.kill()


def test_inline_execution_is_refused_in_production() -> None:
    env = {
        "DATABASE_URL": "postgresql+psycopg://x@y/z",
        "RUN_EXECUTION": "inline",
        "APP_ENV": "test",
        "AUTH_MODE": "dev",
    }
    assert Settings.from_env(env).run_execution is RunExecution.INLINE
    with pytest.raises(ConfigError, match="inline"):
        Settings.from_env(env | {"APP_ENV": "production"}, serves_requests=False)
