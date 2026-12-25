"""Puts the workspace under load, kills a worker in the middle, and checks that nothing is lost.

Needs an empty, migrated database in ``DATABASE_URL``. It starts the API, two run workers and a
scripted model server itself. People in several organizations read, save and generate at the same
time while AI runs are queued; half-way through, one worker is killed without warning.

It fails unless every request is answered without a server error and within the time limits, every
save that was accepted is in the history exactly once, and every AI run finishes successfully.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "packages" / "application-spec" / "examples" / "finance-operations.json"
API = "http://127.0.0.1:8010"
MODEL_PORT = 9110

#: 95% of the requests of each kind must be answered within this many seconds. CI machines are
#: small, so these catch a regression in kind (a missing index, a lock held too long), not in degree.
LIMITS_S = {"list": 1.0, "read": 1.0, "save": 1.5, "code": 4.0, "start run": 1.5}

ENV = os.environ | {
    "APP_ENV": "test",
    "AUTH_MODE": "dev",
    "MODEL_PROFILE": "self-hosted",
    "MODEL_BASE_URL": f"http://127.0.0.1:{MODEL_PORT}/v1",
    "MODEL_ID": "fake-e2e",
    "MODEL_REMOTE": "false",
    "RUN_EXECUTION": "worker",
    "LOG_LEVEL": "WARNING",
}


class Results:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.times: dict[str, list[float]] = defaultdict(list)
        self.statuses: Counter[tuple[str, int]] = Counter()
        self.problems: list[str] = []
        self.saves: Counter[str] = Counter()
        self.runs: list[tuple[dict[str, str], str]] = []

    def problem(self, text: str) -> None:
        with self.lock:
            self.problems.append(text)


def person(results: Results, number: int, until: float) -> None:
    """One person: their own project, in one of five organizations."""
    headers = {"X-Dev-Tenant": f"load-{number % 5}", "X-Dev-User": f"person-{number}"}
    with httpx.Client(base_url=f"{API}/api/v1", headers=headers, timeout=30) as http:

        def call(kind: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
            started = time.perf_counter()
            response = http.request(method, path, **kwargs)
            with results.lock:
                results.times[kind].append(time.perf_counter() - started)
                results.statuses[kind, response.status_code] += 1
            return response

        project = http.post("/projects", json={"name": f"Load {number}"}).raise_for_status().json()["id"]
        spec = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        etag, step = '"r1"', 0
        while time.monotonic() < until:
            step += 1
            spec["metadata"]["description"] = f"Step {step}"
            saved = call("save", "PUT", f"/projects/{project}/spec", json={"spec": spec}, headers={"If-Match": etag})
            if saved.status_code != 200:
                results.problem(f"save answered {saved.status_code}: {saved.text[:200]}")
                return
            etag = saved.headers["ETag"]
            with results.lock:
                results.saves[f"{number}:{project}"] += 1
            call("read", "GET", f"/projects/{project}/spec")
            call("list", "GET", "/projects")
            if step % 3 == 1:
                call("code", "GET", f"/projects/{project}/code")
            if step % 2 == 1:
                started = call(
                    "start run", "POST", f"/projects/{project}/runs", json={"message": "Approve transactions."}
                )
                if started.status_code == 202:
                    with results.lock:
                        results.runs.append((headers, f"/projects/{project}/runs/{started.json()['id']}"))
                elif started.status_code != 429:  # at most three runs per organization at a time
                    results.problem(f"start run answered {started.status_code}: {started.text[:200]}")
            time.sleep(0.1)


def check_saved_work(results: Results) -> None:
    with httpx.Client(base_url=f"{API}/api/v1", timeout=30) as http:
        for key, saves in results.saves.items():
            number, project = key.split(":")
            headers = {"X-Dev-Tenant": f"load-{int(number) % 5}", "X-Dev-User": f"person-{number}"}
            current = http.get(f"/projects/{project}/spec", headers=headers).raise_for_status().json()
            if current["revision"] != saves + 1:
                results.problem(f"project {project}: {saves} saves were accepted, but it is at r{current['revision']}")
        deadline = time.monotonic() + 180  # a dead worker's lease lasts 60 seconds
        waiting = list(results.runs)
        while waiting and time.monotonic() < deadline:
            still = []
            for headers, path in waiting:
                run = http.get(path, headers=headers).raise_for_status().json()
                if run["status"] in ("queued", "running"):
                    still.append((headers, path))
                elif run["status"] != "succeeded":
                    results.problem(f"{path} ended as {run['status']}: {run['error']}")
            waiting = still
            time.sleep(1)
        for _, path in waiting:
            results.problem(f"{path} never finished")


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--people", type=int, default=15)
    parser.add_argument("--seconds", type=float, default=40)
    args = parser.parse_args()
    processes: list[subprocess.Popen[bytes]] = []

    def start(*command: str) -> subprocess.Popen[bytes]:
        process = subprocess.Popen([sys.executable, *command], cwd=ROOT, env=ENV)  # noqa: S603 - fixed commands
        processes.append(process)
        return process

    worker = ("-m", "workspace_api.run_worker", "--concurrency", "2", "--poll", "0.2")
    results = Results()
    try:
        # Slow enough that the worker is in the middle of runs when it is killed.
        start("scripts/e2e/fake_openai_server.py", "--port", str(MODEL_PORT), "--delay", "1")
        start("-m", "uvicorn", "workspace_api.main:app", "--port", "8010", "--log-level", "warning")
        doomed = start(*worker)
        start(*worker)
        for _ in range(60):
            try:
                if httpx.get(f"{API}/readyz").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.5)
        else:
            print("::error title=load test::the API did not become ready")
            return 1
        until = time.monotonic() + args.seconds
        people = [threading.Thread(target=person, args=(results, n, until)) for n in range(args.people)]
        for thread in people:
            thread.start()
        time.sleep(args.seconds / 2)
        doomed.send_signal(signal.SIGKILL)
        print("killed one worker", flush=True)
        for thread in people:
            thread.join()
        check_saved_work(results)
        for process in processes:
            if process is not doomed and process.poll() is not None:
                results.problem(f"a process ended on its own with {process.returncode}")
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()

    for kind, limit in LIMITS_S.items():
        times = results.times[kind]
        if len(times) < 20:
            results.problem(f"{kind}: only {len(times)} requests, too few to judge")
            continue
        p95 = statistics.quantiles(times, n=20)[-1]
        print(f"{kind:>10}: {len(times):5} requests, median {statistics.median(times):.3f} s, p95 {p95:.3f} s")
        if p95 > limit:
            results.problem(f"{kind}: p95 is {p95:.2f} s, the limit is {limit} s")
    errors = {f"{kind} {status}": n for (kind, status), n in results.statuses.items() if status >= 500}
    if errors:
        results.problem(f"server errors: {errors}")
    for problem in results.problems[:20]:
        print(f"::error title=load test::{problem}")
    total, saves = sum(results.statuses.values()), sum(results.saves.values())
    print(
        f"{'::notice title=load test::' if not results.problems else ''}{total} requests, {saves} saves and "
        f"{len(results.runs)} AI runs with one worker killed: {len(results.problems)} problems"
    )
    return 1 if results.problems else 0


if __name__ == "__main__":
    sys.exit(main())
