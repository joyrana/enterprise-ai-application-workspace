"""Phase 1: the API stays responsive during model calls, and bad input is a client error."""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import QueuePool

from model_gateway import Capabilities, FakeProvider
from workspace_api import runs
from workspace_api.ai import ModelRuntime
from workspace_api.auth import Principal
from workspace_api.db import ALL_TENANTS
from workspace_api.logs import JsonFormatter
from workspace_api.schemas import RunCreate
from workspace_skills import default_registry

pytestmark = pytest.mark.db

HEADERS = {"X-Dev-Tenant": "acme", "X-Dev-User": "alice"}


class BlockingProvider(FakeProvider):
    """Holds every call until released, like a slow model."""

    def __init__(self) -> None:
        super().__init__([])
        self.entered = threading.Semaphore(0)
        self.release = threading.Event()
        self.closed = 0

    def complete(self, *args: Any, **kwargs: Any) -> Any:
        self.entered.release()
        self.release.wait(20)
        raise RuntimeError("released")

    def close(self) -> None:
        self.closed += 1


def _runtime(provider: FakeProvider) -> ModelRuntime:
    return ModelRuntime("fake:m", "fake", "m", Capabilities(remote=False), lambda: provider)


def test_slow_model_calls_hold_no_database_connections(
    app: FastAPI, client: TestClient, make_project: Callable[..., dict[str, Any]]
) -> None:
    provider = BlockingProvider()
    runtime, registry, db = _runtime(provider), default_registry(), app.state.db
    threads = []
    for index in range(20):
        tenant = f"tenant-{index}"
        project = make_project(headers={"X-Dev-Tenant": tenant, "X-Dev-User": "u"})
        with db.new_session(ALL_TENANTS) as session:
            run, _ = runs.create_run(
                session,
                Principal(tenant, "u"),
                uuid.UUID(project["id"]),
                RunCreate(message="Build an app"),
                None,
                runtime,
                registry,
            )
        threads.append(threading.Thread(target=runs.execute_run, args=(db, run.id, runtime, registry)))
    try:
        for thread in threads:
            thread.start()
        for _ in threads:
            assert provider.entered.acquire(timeout=20)
        pool = db.engine.pool
        assert isinstance(pool, QueuePool)
        assert pool.checkedout() == 0
        started = time.monotonic()
        assert client.get("/api/v1/projects").status_code == 200
        assert client.get("/readyz").status_code == 200
        assert time.monotonic() - started < 1
    finally:
        provider.release.set()
        for thread in threads:
            thread.join(20)
    assert provider.closed == 20


def _cursor(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "path",
    [
        "/spec/revisions/99999999999",
        "/code?revision=99999999999",
        "/code/diff?from=99999999999",
        "/ui?revision=99999999999",
        "/audit?cursor=" + _cursor({"before": 10**30}),
        "/audit?cursor=" + _cursor({"before": True}),
        "/spec/revisions?cursor=" + _cursor({"before": -1}),
    ],
)
def test_out_of_range_numbers_are_client_errors(
    client: TestClient, make_project: Callable[..., dict[str, Any]], path: str
) -> None:
    response = client.get(f"/api/v1/projects/{make_project()['id']}{path}")
    assert response.status_code in (400, 422), response.text


def test_nul_characters_are_refused(client: TestClient, make_project: Callable[..., dict[str, Any]]) -> None:
    project = make_project()["id"]
    assert client.post("/api/v1/projects", json={"name": "a\x00b"}).status_code == 422
    response = client.post(f"/api/v1/projects/{project}/runs", json={"message": "a\x00b"})
    assert response.status_code == 422
    revision = client.get(f"/api/v1/projects/{project}/spec").json()
    revision["spec"]["metadata"]["tags"] = ["ok", "b\x00d"]
    response = client.put(
        f"/api/v1/projects/{project}/spec", json={"spec": revision["spec"]}, headers={"If-Match": '"r1"'}
    )
    assert response.status_code == 422
    assert "/spec/metadata/tags/1" in response.text


def test_failed_runs_report_the_tokens_they_used(app: FastAPI, client: TestClient) -> None:
    app.state.model_runtime = _runtime(FakeProvider(["not json", "still not json"]))
    project = client.post("/api/v1/projects", json={"name": "Usage"}).json()["id"]
    run = client.post(f"/api/v1/projects/{project}/runs", json={"message": "Build an app"}).json()
    done = client.get(f"/api/v1/projects/{project}/runs/{run['id']}").json()
    assert done["status"] == "failed"
    assert done["model"]["calls"] == 2
    assert done["model"]["usage"]["total_tokens"] > 0


def test_log_lines_keep_their_context() -> None:
    record = logging.makeLogRecord({"name": "x", "levelno": 30, "levelname": "WARNING", "msg": "ai run failed"})
    record.run_id, record.kind = "r-1", "timeout"
    line = json.loads(JsonFormatter().format(record))
    assert line["message"] == "ai run failed"
    assert (line["run_id"], line["kind"], line["level"]) == ("r-1", "timeout", "warning")
