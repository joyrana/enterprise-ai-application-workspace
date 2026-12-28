"""Phase 9: a slow or absent dependency degrades the service, it does not take it down (ADR-0027)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from skill_sdk.workflow import BUILT_IN_WORKFLOWS
from workspace_api import run_worker, runs, workflows
from workspace_api.db import ALL_TENANTS, WORKER_LIMITS, Database, TimeLimits, WorkflowRun
from workspace_api.retention import RetentionPolicy
from workspace_skills import default_registry

from .test_workflows_api import DISCOVERY

pytestmark = pytest.mark.db


@pytest.fixture
def impatient(app: FastAPI, database_url: str) -> Database:
    app.state.db.engine.dispose()
    app.state.db = Database(database_url, limits=TimeLimits(statement=1, lock=1))
    return app.state.db  # type: ignore[no-any-return]


def assert_try_again(response: Any) -> None:
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    body = response.json()
    assert body["type"] == "urn:workspace:error:database-unavailable"
    assert "SELECT" not in response.text


def test_a_blocked_table_answers_try_again_instead_of_hanging(
    impatient: Database, client: TestClient, database_url: str
) -> None:
    engine = create_engine(database_url)
    with engine.connect() as migration:
        migration.execute(text("LOCK TABLE projects IN ACCESS EXCLUSIVE MODE"))
        started = time.monotonic()
        assert_try_again(client.get("/api/v1/projects"))
        assert time.monotonic() - started < 5
        migration.rollback()
    engine.dispose()
    assert client.get("/api/v1/projects").status_code == 200


def test_an_absent_database_answers_try_again(app: FastAPI, client: TestClient, database_url: str) -> None:
    app.state.db.engine.dispose()
    app.state.db = Database(database_url.replace("/workspace_test_", "/gone_workspace_test_"))
    assert_try_again(client.get("/api/v1/projects"))
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200  # restarting the API would not help
    app.state.db.engine.dispose()
    app.state.db = Database(database_url)


def test_limits_apply_to_every_transaction_and_differ_for_workers(database_url: str) -> None:
    for limits, expected in ((TimeLimits(), ("15s", "5s")), (WORKER_LIMITS, ("1min", "30s"))):
        db = Database(database_url, limits=limits)
        with db.new_session("acme") as session:
            for _ in range(2):  # set again after a commit
                show = (session.scalar(text("SHOW statement_timeout")), session.scalar(text("SHOW lock_timeout")))
                assert show == expected
                session.commit()
        db.dispose()


def test_database_errors_do_not_put_content_into_logs(database_url: str) -> None:
    db = Database(database_url, limits=TimeLimits(statement=1))
    with db.new_session("acme") as session, pytest.raises(OperationalError) as error:
        session.execute(text("SELECT pg_sleep(3), :secret"), {"secret": "the merger is on Friday"})
    assert "merger" not in str(error.value)
    db.dispose()


def _start(client: TestClient) -> tuple[str, str]:
    project = client.post("/api/v1/projects", json={"name": "Assets"}).json()["id"]
    body = {"definition_id": next(iter(BUILT_IN_WORKFLOWS)), "message": "Track laptops"}
    started = client.post(f"/api/v1/projects/{project}/workflows", json=body)
    assert started.status_code == 202, started.text
    return project, started.json()["id"]


@pytest.fixture
def newer_definition(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    def upgrade() -> None:
        key, definition = next(iter(BUILT_IN_WORKFLOWS.items()))
        monkeypatch.setitem(workflows.BUILT_IN_WORKFLOWS, key, definition.model_copy(update={"version": "99.0.0"}))

    return upgrade


def test_workflows_of_an_earlier_version_stay_readable(
    ai: Callable[..., Any], client: TestClient, newer_definition: Callable[[], None]
) -> None:
    ai(DISCOVERY)
    project, workflow = _start(client)
    newer_definition()
    listed = client.get(f"/api/v1/projects/{project}/workflows")
    assert listed.status_code == 200
    assert [(w["id"], w["can_resume"]) for w in listed.json()["items"]] == [(workflow, False)]
    assert client.post(f"/api/v1/projects/{project}/workflows/{workflow}/resume").status_code == 409

    # The person can still use the proposals it made. The next step does not start.
    [run_id] = listed.json()["items"][0]["steps"][0]["run_ids"]
    run = client.get(f"/api/v1/projects/{project}/runs/{run_id}").json()
    decisions = [{"proposal_id": p["proposal_id"], "decision": "accept"} for p in run["proposals"]]
    applied = client.post(
        f"/api/v1/projects/{project}/runs/{run_id}/apply", json={"decisions": decisions}, headers={"If-Match": '"r1"'}
    )
    assert applied.status_code == 200, applied.text
    after = client.get(f"/api/v1/projects/{project}/workflows/{workflow}").json()
    assert after["status"] == "failed"
    assert "earlier version" in str(after["steps"])


def test_one_broken_workflow_does_not_stop_the_cleanup_of_others(
    ai: Callable[..., Any],
    client: TestClient,
    admin_engine: Engine,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ai(DISCOVERY, DISCOVERY)
    projects = [_start(client)[0] for _ in range(2)]
    with admin_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', '*', true)"))
        conn.execute(
            text(
                "UPDATE workflow_runs SET status = 'running', attempts = 3, "
                "lease_expires_at = now() - interval '1 minute'"
            )
        )
    real = workflows.on_run_finished

    def broken_for_first(session: Any, run: WorkflowRun, *rest: Any) -> Any:
        if str(run.project_id) == projects[0]:
            raise RuntimeError("bad state")
        return real(session, run, *rest)

    monkeypatch.setattr(workflows, "on_run_finished", broken_for_first)
    db = Database(database_url, run_execution=runs.RunExecution.WORKER)
    with caplog.at_level(logging.ERROR):
        run_worker.Sweeper(db, default_registry(), RetentionPolicy())()
    assert "workflow not updated" in caplog.text
    for project in projects:
        [run] = client.get(f"/api/v1/projects/{project}/runs").json()["items"]
        assert (run["status"], run["error"]["kind"]) == ("failed", "interrupted")
    with db.new_session(ALL_TENANTS) as session:
        assert runs.fail_abandoned(session, default_registry()) == 0
    db.dispose()


def test_a_worker_drains_all_slots_within_one_deadline(monkeypatch: pytest.MonkeyPatch, database_url: str) -> None:
    """Four stuck runs must not add up to four times the grace period."""
    stuck = threading.Event()
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setattr(run_worker.ModelRuntime, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(run_worker, "step", lambda *_: stuck.wait(30))
    stop = threading.Event()
    stop.set()
    monkeypatch.setattr(run_worker, "stop_on_signals", lambda: stop)

    def poll(step: Callable[[], bool], stopped: threading.Event, **_: Any) -> None:
        if threading.current_thread() is not threading.main_thread():
            step()

    monkeypatch.setattr(run_worker, "poll", poll)
    started = time.monotonic()
    with ThreadPoolExecutor(1):
        assert run_worker.main(["--concurrency", "4", "--drain", "1"]) == 0
    assert time.monotonic() - started < 3
    stuck.set()
