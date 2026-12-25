"""Prometheus metrics of the workspace (ADR-0024). Labels never hold tenant or user ids."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

REQUESTS = Counter("workspace_http_requests_total", "HTTP requests.", ["method", "route", "status"])
REQUEST_SECONDS = Histogram(
    "workspace_http_request_duration_seconds",
    "HTTP request duration.",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
RUNS = Counter("workspace_ai_runs_total", "Finished AI runs.", ["skill", "status", "error_kind"])
RUN_WAIT_SECONDS = Histogram(
    "workspace_ai_run_wait_seconds", "Time an AI run waited for a worker.", buckets=(1, 2, 5, 10, 30, 60, 120, 300, 900)
)
RUN_SECONDS = Histogram(
    "workspace_ai_run_duration_seconds",
    "AI run execution time.",
    ["skill"],
    buckets=(1, 2, 5, 10, 20, 40, 80, 160, 320),
)
MODEL_CALLS = Counter("workspace_model_calls_total", "Model calls.", ["model", "outcome"])
MODEL_CALL_SECONDS = Histogram(
    "workspace_model_call_duration_seconds",
    "Model call duration.",
    ["model"],
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)
MODEL_TOKENS = Counter("workspace_model_tokens_total", "Model tokens.", ["model", "kind"])
CIRCUIT = Gauge("workspace_model_circuit_open", "1 while this process fails model calls fast.")
LEASES_LOST = Counter("workspace_leases_lost_total", "Results discarded because another worker took over.", ["kind"])
BUILDS = Counter("workspace_builds_total", "Finished isolated builds.", ["status"])
BUILD_SECONDS = Histogram(
    "workspace_build_duration_seconds", "Build duration.", buckets=(5, 10, 20, 40, 80, 160, 320, 840)
)
REFUSED = Counter("workspace_requests_refused_total", "Requests refused by a limit.", ["limit"])
