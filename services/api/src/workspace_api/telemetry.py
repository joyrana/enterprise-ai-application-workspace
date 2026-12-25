"""Metrics (Prometheus) and traces (OpenTelemetry), ADR-0024.

Metrics are served on their own port (``METRICS_PORT``), never by the public API. Traces are sent
when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set. Neither carries prompts, specification text, tenant
ids or user ids.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import REGISTRY, start_http_server
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import func, select

from model_gateway import Capabilities, CircuitBreaker, Message, ModelError, ModelProvider, RawCompletion

from .db import ALL_TENANTS, Build, Database, WorkflowRun
from .metrics import CIRCUIT, MODEL_CALL_SECONDS, MODEL_CALLS, MODEL_TOKENS

log = logging.getLogger("workspace_api.telemetry")
tracer = trace.get_tracer("workspace_api")


class DatabaseCollector(Collector):
    """Queue and connection-pool state, read when Prometheus asks.

    The API exports this, not the workers: the queue matters most when every worker is gone.
    """

    def __init__(self, db: Database, max_age_s: float = 10.0) -> None:
        self._db = db
        self._max_age_s = max_age_s
        self._cached: tuple[float, list[Metric]] = (float("-inf"), [])

    def describe(self) -> Iterable[Metric]:
        return []

    def collect(self) -> Iterable[Metric]:
        at, metrics = self._cached
        if time.monotonic() - at > self._max_age_s:
            metrics = self._read()
            self._cached = (time.monotonic(), metrics)
        return metrics

    def _read(self) -> list[Metric]:
        up = GaugeMetricFamily("workspace_database_up", "1 when the API can query the database.")
        waiting = GaugeMetricFamily("workspace_queue_depth", "Work waiting for a worker.", labels=["queue"])
        oldest = GaugeMetricFamily(
            "workspace_queue_oldest_seconds", "How long the oldest waiting item has waited.", labels=["queue"]
        )
        pool = GaugeMetricFamily("workspace_db_connections_in_use", "Pooled connections checked out.")
        checked_out = getattr(self._db.engine.pool, "checkedout", None)
        if callable(checked_out):
            pool.add_metric([], checked_out())
        try:
            with self._db.new_session(ALL_TENANTS) as session:
                for queue, model in (("ai_runs", WorkflowRun), ("builds", Build)):
                    count, age = session.execute(
                        select(
                            func.count(),
                            func.coalesce(func.extract("epoch", func.now() - func.min(model.created_at)), 0),
                        ).where(model.status == "queued")
                    ).one()
                    waiting.add_metric([queue], count)
                    oldest.add_metric([queue], float(age))
            up.add_metric([], 1)
        except Exception:
            log.warning("queue metrics unavailable", exc_info=True)
            up.add_metric([], 0)
        return [up, waiting, oldest, pool]


def serve_metrics(db: Database | None = None) -> Any:
    """Start the metrics server if ``METRICS_PORT`` is set. Returns a function that stops it."""
    port = os.environ.get("METRICS_PORT", "").strip()
    if not port:
        return lambda: None
    collector = DatabaseCollector(db) if db is not None else None
    if collector is not None:
        REGISTRY.register(collector)
    server, thread = start_http_server(int(port))
    log.info("metrics server started", extra={"port": int(port)})

    def stop() -> None:
        server.shutdown()
        server.server_close()
        thread.join(5)
        if collector is not None:
            REGISTRY.unregister(collector)

    return stop


# --------------------------------------------------------------------------- traces

_propagator = TraceContextTextMapPropagator()


def configure_tracing(service: str) -> None:
    """For workers. In the API, FastAPI sets up the exporter from the same variables."""
    os.environ.setdefault("OTEL_SERVICE_NAME", service)
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)


def current_trace_parent() -> str | None:
    """The current trace, to store with queued work so its execution joins the same trace."""
    carrier: dict[str, str] = {}
    _propagator.inject(carrier)
    return carrier.get("traceparent")


@contextmanager
def run_span(trace_parent: str | None) -> Iterator[trace.Span]:
    parent = _propagator.extract({"traceparent": trace_parent} if trace_parent else {})
    with tracer.start_as_current_span("ai.run", context=parent, kind=SpanKind.CONSUMER) as span:
        yield span


# --------------------------------------------------------------------------- model calls


class ObservedProvider:
    """A ``ModelProvider`` that measures every call. It records sizes and outcomes, never text."""

    def __init__(self, inner: ModelProvider, breaker: CircuitBreaker | None) -> None:
        self._inner = inner
        self._breaker = breaker

    @property
    def profile(self) -> str:
        return self._inner.profile

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def capabilities(self) -> Capabilities:
        return self._inner.capabilities

    def complete(
        self, messages: list[Message], *, json_schema: dict[str, Any] | None, schema_name: str, timeout_s: float
    ) -> RawCompletion:
        started = time.perf_counter()
        outcome = "unexpected"
        with tracer.start_as_current_span(
            "model.call",
            kind=SpanKind.CLIENT,
            attributes={"gen_ai.request.model": self.model_id, "gen_ai.output.type": schema_name},
            record_exception=False,
        ) as span:
            try:
                result = self._inner.complete(
                    messages, json_schema=json_schema, schema_name=schema_name, timeout_s=timeout_s
                )
                outcome = "ok"
                for kind, count in (("input", result.usage.prompt_tokens), ("output", result.usage.completion_tokens)):
                    MODEL_TOKENS.labels(self.model_id, kind).inc(count)
                    span.set_attribute(f"gen_ai.usage.{kind}_tokens", count)
                return result
            except ModelError as error:
                outcome = error.kind.value
                span.set_status(Status(StatusCode.ERROR, outcome))
                raise
            finally:
                MODEL_CALLS.labels(self.model_id, outcome).inc()
                MODEL_CALL_SECONDS.labels(self.model_id).observe(time.perf_counter() - started)
                if self._breaker is not None:
                    CIRCUIT.set(0 if self._breaker.state == "closed" else 1)

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if callable(close):
            close()
