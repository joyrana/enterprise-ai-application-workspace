"""Phase 6: metrics, traces, rate limits and token limits (ADR-0024)."""

from __future__ import annotations

import socket
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY
from sqlalchemy import text, update

from model_gateway import Capabilities, CircuitBreaker, ErrorKind, FakeProvider, ModelError
from workspace_api import telemetry
from workspace_api.ai import ModelRuntime
from workspace_api.app import create_app
from workspace_api.config import Environment, Settings
from workspace_api.db import ALL_TENANTS, UsageDaily, WorkflowRun
from workspace_api.errors import RateLimited
from workspace_api.ratelimit import MAX_PEOPLE, RateLimiter

pytestmark = pytest.mark.db

ANSWER = {"is_application_request": True, "objective": "Track laptops."}


def use_model(app: FastAPI, *replies: Any, model: str = "m", breaker: CircuitBreaker | None = None) -> FakeProvider:
    provider = FakeProvider(list(replies), model_id=model)
    app.state.model_runtime = ModelRuntime(
        "f:m", "f", model, Capabilities(remote=False), lambda: provider, breaker=breaker
    )
    return provider


def start_run(client: TestClient, message: str = "Build an app") -> Any:
    pid = client.post("/api/v1/projects", json={"name": "P"}).json()["id"]
    return client.post(f"/api/v1/projects/{pid}/runs", json={"message": message})


def value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


# --------------------------------------------------------------------------- metrics


def test_requests_are_counted_by_route_never_by_id(client: TestClient) -> None:
    labels = {"method": "GET", "route": "/api/v1/projects/{project_id}", "status": "404"}
    before = value("workspace_http_requests_total", **labels)
    missing = str(uuid.uuid4())
    client.get(f"/api/v1/projects/{missing}")
    assert value("workspace_http_requests_total", **labels) == before + 1
    routes = {s.labels.get("route", "") for m in REGISTRY.collect() for s in m.samples}
    assert not any(missing in route for route in routes)


def test_model_calls_and_a_provider_outage_show_up(app: FastAPI, client: TestClient) -> None:
    use_model(app, ANSWER, model="metered")
    start_run(client)
    assert value("workspace_model_tokens_total", model="metered", kind="input") == 100
    assert value("workspace_model_calls_total", model="metered", outcome="ok") == 1
    assert value("workspace_ai_runs_total", skill="business-discovery", status="succeeded", error_kind="") >= 1

    breaker = CircuitBreaker(failure_threshold=1, cooldown_s=60)
    use_model(app, ModelError(ErrorKind.UNAVAILABLE), model="broken", breaker=breaker)
    start_run(client)
    assert value("workspace_model_calls_total", model="broken", outcome="provider_unavailable") == 1
    assert value("workspace_model_circuit_open") == 1
    use_model(app, ANSWER, model="fixed", breaker=CircuitBreaker())
    start_run(client)
    assert value("workspace_model_circuit_open") == 0


def test_a_queue_without_workers_is_visible_from_the_api(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_model(app, ANSWER)
    start_run(client)
    db = app.state.db
    with db.new_session(ALL_TENANTS) as session:
        session.execute(
            update(WorkflowRun).values(status="queued", created_at=datetime.now(UTC) - timedelta(minutes=10))
        )
        session.commit()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv("METRICS_PORT", str(port))
    stop = telemetry.serve_metrics(db)
    try:
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5).read().decode()
    finally:
        stop()
    lines = dict(line.rsplit(" ", 1) for line in page.splitlines() if not line.startswith("#"))
    assert float(lines['workspace_queue_depth{queue="ai_runs"}']) == 1
    assert float(lines['workspace_queue_oldest_seconds{queue="ai_runs"}']) >= 600
    assert float(lines["workspace_database_up"]) == 1
    assert "acme" not in page  # no tenant names


def test_the_public_api_does_not_serve_metrics(client: TestClient) -> None:
    assert client.get("/metrics").status_code == 404


# --------------------------------------------------------------------------- traces


def test_a_run_joins_the_trace_of_its_request_without_any_text(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer("test"))
    use_model(app, ANSWER)
    with provider.get_tracer("test").start_as_current_span("request") as request_span:
        parent = telemetry.current_trace_parent()
        assert parent is not None
        trace_id = request_span.get_span_context().trace_id
        with telemetry.run_span(parent) as span:
            assert span.get_span_context().trace_id == trace_id
    assert not trace.get_current_span().get_span_context().is_valid
    start_run(client, "very secret plans")
    spans = {s.name: s for s in exporter.get_finished_spans()}
    call = spans["model.call"]
    assert call.attributes is not None
    assert call.attributes["gen_ai.usage.input_tokens"] == 100
    assert call.parent is not None
    assert "secret" not in "".join(s.to_json() for s in exporter.get_finished_spans())


# --------------------------------------------------------------------------- limits


def test_rate_limit_refills_and_is_per_person() -> None:
    now = [0.0]
    limiter = RateLimiter(60, clock=lambda: now[0])
    for _ in range(60):
        limiter.check("acme", "alice")
    with pytest.raises(RateLimited) as refused:
        limiter.check("acme", "alice")
    assert refused.value.retry_after_s == 2
    limiter.check("acme", "bob")
    now[0] += 5
    limiter.check("acme", "alice", cost=5)
    with pytest.raises(RateLimited):
        limiter.check("acme", "alice")
    for i in range(MAX_PEOPLE + 5):
        limiter.check("t", f"u{i}")
    assert len(limiter._buckets) == MAX_PEOPLE


def test_the_api_answers_429_with_retry_after(database_url: str) -> None:
    settings = Settings(database_url=database_url, environment=Environment.TEST, rate_limit_per_minute=3)
    headers = {"X-Dev-Tenant": "acme", "X-Dev-User": "script"}
    with TestClient(create_app(settings, model_runtime=None), headers=headers) as c:
        codes = [c.get("/api/v1/me").status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        refused = c.get("/api/v1/me")
        assert int(refused.headers["retry-after"]) >= 1
        assert refused.json()["type"] == "urn:workspace:error:rate-limited"
        assert c.get("/healthz").status_code == 200


def test_daily_token_limit(app: FastAPI, client: TestClient) -> None:
    use_model(app, *[ANSWER] * 5)
    app.state.db._info["daily_token_limit"] = 300
    assert start_run(client).status_code == 202  # 150 tokens each
    assert start_run(client).status_code == 202
    refused = start_run(client)
    assert refused.status_code == 429
    assert refused.json()["type"] == "urn:workspace:error:token-limit-reached"
    assert 0 < int(refused.headers["retry-after"]) <= 86_401
    other = {"X-Dev-Tenant": "globex", "X-Dev-User": "mallory"}
    pid = client.post("/api/v1/projects", json={"name": "P"}, headers=other).json()["id"]
    assert client.post(f"/api/v1/projects/{pid}/runs", json={"message": "x"}, headers=other).status_code == 202

    report = client.get("/api/v1/org/usage").json()
    assert (report["used_today"], report["daily_token_limit"]) == (300, 300)
    assert [(d["runs"], d["tokens"]) for d in report["days"]] == [(2, 300)]

    with app.state.db.new_session("acme") as session:  # a new day
        session.execute(update(UsageDaily).values(day=text("day - 1")))
        session.commit()
    assert start_run(client).status_code == 202


def test_a_workflow_stops_at_the_limit_instead_of_spending_more(app: FastAPI, client: TestClient) -> None:
    use_model(app, ANSWER | {"requirements": [{"title": "Record laptops", "priority": "must"}]}, ANSWER)
    app.state.db._info["daily_token_limit"] = 150
    pid = client.post("/api/v1/projects", json={"name": "P"}).json()["id"]
    base = f"/api/v1/projects/{pid}"
    body = {"definition_id": "requirements-pipeline", "message": "laptops"}
    wf = client.post(f"{base}/workflows", json=body).json()
    run_id = client.get(f"{base}/workflows/{wf['id']}").json()["steps"][0]["run_ids"][0]
    run = client.get(f"{base}/runs/{run_id}").json()
    decisions = [{"proposal_id": p["proposal_id"], "decision": "accept"} for p in run["proposals"]]
    applied = client.post(f"{base}/runs/{run_id}/apply", json={"decisions": decisions}, headers={"If-Match": '"r1"'})
    assert applied.status_code == 200
    after = client.get(f"{base}/workflows/{wf['id']}").json()
    assert after["status"] == "failed"
    assert "tokens for today" in after["steps"][1]["reason"]
    assert after["can_resume"] is True
