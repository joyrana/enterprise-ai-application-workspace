"""Phase 3: what each project role may do, on every project route (ADR-0021)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from model_gateway import Capabilities, FakeProvider
from workspace_api.ai import ModelRuntime
from workspace_api.routes import api

pytestmark = pytest.mark.db

ID = "00000000-0000-4000-8000-000000000001"
READ, EDIT, MANAGE = "viewer", "editor", "admin"
ROLES = ("viewer", "editor", "approver", "admin")

#: The weakest role each project route accepts. A new route must be added here to pass.
MATRIX: dict[tuple[str, str], str] = {
    ("GET", ""): READ,
    ("DELETE", ""): MANAGE,
    ("GET", "/spec"): READ,
    ("PUT", "/spec"): EDIT,
    ("POST", "/spec/validate"): READ,
    ("POST", "/impact"): READ,
    ("GET", "/spec/revisions"): READ,
    ("GET", "/spec/revisions/{revision}"): READ,
    ("GET", "/audit"): READ,
    ("GET", "/skills"): READ,
    ("POST", "/runs"): EDIT,
    ("GET", "/runs"): READ,
    ("GET", "/runs/{run_id}"): READ,
    ("POST", "/runs/{run_id}/apply"): EDIT,
    ("POST", "/workflows"): EDIT,
    ("GET", "/workflows"): READ,
    ("GET", "/workflows/{workflow_id}"): READ,
    ("POST", "/workflows/{workflow_id}/resume"): EDIT,
    ("POST", "/workflows/{workflow_id}/cancel"): EDIT,
    ("GET", "/ui"): READ,
    ("GET", "/code"): READ,
    ("GET", "/code/file"): READ,
    ("GET", "/code/diff"): READ,
    ("GET", "/code.zip"): READ,
    ("POST", "/code/upgrade"): EDIT,
    ("POST", "/builds"): EDIT,
    ("GET", "/builds"): READ,
    ("GET", "/builds/{build_id}"): READ,
    ("GET", "/policy"): READ,
    ("GET", "/members"): READ,
    ("PUT", "/members/{user_id}"): MANAGE,
    ("DELETE", "/members/{user_id}"): MANAGE,
}
PREFIX = "/api/v1/projects/{project_id}"


def headers(user: str, roles: str = "") -> dict[str, str]:
    return {"X-Dev-Tenant": "acme", "X-Dev-User": user, "X-Dev-Roles": roles}


def test_every_project_route_is_in_the_matrix() -> None:
    routes = {
        (method, route.path.removeprefix(PREFIX))
        for route in api.routes
        if isinstance(route, APIRoute) and route.path.startswith(PREFIX)
        for method in route.methods
    }
    assert routes == set(MATRIX)


def _call(client: TestClient, spec: dict[str, Any], pid: str, method: str, path: str, user: str) -> int:
    bodies: dict[str, Any] = {
        "/spec": {"spec": spec},
        "/spec/validate": spec,
        "/impact": spec,
        "/runs": {"message": "Build an app"},
        "/runs/{run_id}/apply": {"decisions": [{"proposal_id": "p", "decision": "accept"}]},
        "/workflows": {"definition_id": "requirements-pipeline", "message": "Build an app"},
        "/members/{user_id}": {"role": "viewer"},
    }
    url = f"/api/v1/projects/{pid}{path}"
    for name in ("run_id", "workflow_id", "build_id"):
        url = url.replace("{" + name + "}", ID)
    url = url.replace("{revision}", "1").replace("{user_id}", "someone")
    params = {"path": "README.md", "from": "1"} if method == "GET" and path.startswith("/code/") else None
    if (method, path) == ("DELETE", ""):
        params = {"confirm_name": "P"}
    body = bodies.get(path) if method in ("POST", "PUT") else None
    response = client.request(method, url, json=body, params=params, headers={**headers(user), "If-Match": '"r1"'})
    return response.status_code


@pytest.mark.parametrize("role", [*ROLES, "none"])
def test_matrix(app: FastAPI, client: TestClient, role: str) -> None:
    app.state.model_runtime = ModelRuntime(
        "f:m", "f", "m", Capabilities(remote=False), lambda: FakeProvider(["{}"] * 50)
    )
    setting = {"access": {"default_project_role": "none"}}
    assert (
        client.put("/api/v1/org/access", json=setting, headers={**headers("boss", "org-admin"), "If-Match": '"v0"'})
    ).status_code == 200
    for (method, path), need in MATRIX.items():
        pid = client.post("/api/v1/projects", json={"name": "P"}, headers=headers("owner")).json()["id"]
        base = f"/api/v1/projects/{pid}"
        spec = client.get(f"{base}/spec", headers=headers("owner")).json()["spec"]
        if role != "none":
            assert client.put(f"{base}/members/pat", json={"role": role}, headers=headers("owner")).status_code == 200
        status = _call(client, spec, pid, method, path, "pat")
        if role == "none":
            assert status == 404, (method, path, status)
        elif ROLES.index(role) >= ROLES.index(need):
            # Allowed: whatever happens next (404 for the made-up run id, 422, ...) is not about roles.
            assert status not in (401, 403, 500), (method, path, status)
        else:
            assert status == 403, (method, path, status)


def test_projects_are_hidden_without_a_role(client: TestClient) -> None:
    client.put(
        "/api/v1/org/access",
        json={"access": {"default_project_role": "none"}},
        headers={**headers("boss", "org-admin"), "If-Match": '"v0"'},
    )
    pid = client.post("/api/v1/projects", json={"name": "Secret"}, headers=headers("owner")).json()["id"]

    def visible(user: str, roles: str = "") -> list[str]:
        items = client.get("/api/v1/projects", headers=headers(user, roles)).json()["items"]
        return [p["my_role"] for p in items]

    assert visible("owner") == ["admin"]
    assert visible("stranger") == []
    assert visible("boss", "org-admin") == ["admin"]
    client.put(f"/api/v1/projects/{pid}/members/stranger", json={"role": "viewer"}, headers=headers("owner"))
    assert visible("stranger") == ["viewer"]


def test_the_last_admin_stays_and_changes_are_audited(client: TestClient) -> None:
    pid = client.post("/api/v1/projects", json={"name": "P"}, headers=headers("owner")).json()["id"]
    base = f"/api/v1/projects/{pid}/members"
    assert client.delete(f"{base}/owner", headers=headers("owner")).status_code == 409
    assert client.put(f"{base}/owner", json={"role": "viewer"}, headers=headers("owner")).status_code == 409
    assert client.put(f"{base}/next", json={"role": "admin"}, headers=headers("owner")).status_code == 200
    assert client.delete(f"{base}/owner", headers=headers("next")).status_code == 204
    events = client.get(f"/api/v1/projects/{pid}/audit", headers=headers("next")).json()["items"]
    assert [e["action"] for e in events[:2]] == ["project.member.removed", "project.member.set"]


def test_only_org_admins_change_access_settings(client: TestClient) -> None:
    body = {"access": {"default_project_role": "editor"}}
    url = "/api/v1/org/access"
    assert client.put(url, json=body, headers={**headers("u"), "If-Match": '"v0"'}).status_code == 403
    admin = headers("boss", "org-admin")
    assert client.put(url, json=body, headers=admin).status_code == 428
    assert client.put(url, json=body, headers={**admin, "If-Match": '"v0"'}).json()["version"] == 1
    assert client.put(url, json=body, headers={**admin, "If-Match": '"v0"'}).status_code == 412


# --------------------------------------------------------------------------- confirming


@pytest.fixture
def team(client: TestClient, example_spec: dict[str, Any]) -> Callable[..., Any]:
    """A project with an editor (ed) and two approvers (ann, bob). Returns save(user, change)."""
    pid = client.post("/api/v1/projects", json={"name": "P"}, headers=headers("owner")).json()["id"]
    for user, role in (("ed", "editor"), ("ann", "approver"), ("bob", "approver")):
        client.put(f"/api/v1/projects/{pid}/members/{user}", json={"role": role}, headers=headers("owner"))
    base = f"/api/v1/projects/{pid}/spec"

    def save(user: str, change: Callable[[dict[str, Any]], None]) -> Any:
        current = client.get(base, headers=headers(user))
        spec = copy.deepcopy(current.json()["spec"])
        change(spec)
        return client.put(base, json={"spec": spec}, headers={**headers(user), "If-Match": current.headers["etag"]})

    return save


def _objective(value: str, status: str, by: str | None = None) -> Callable[[dict[str, Any]], None]:
    def change(spec: dict[str, Any]) -> None:
        spec["objective"] |= {
            "value": value,
            "status": status,
            "confirmed_by": by,
            "provenance": {"source": "user", "actor": "x"},
        }

    return change


def test_confirming_needs_an_approver_and_the_server_records_who(team: Callable[..., Any]) -> None:
    refused = team("ed", _objective("Track laptops", "confirmed", "bob"))
    assert refused.status_code == 403
    assert refused.json()["errors"][0]["path"] == "/objective"
    assert team("ed", _objective("Track laptops", "proposed")).status_code == 200
    saved = team("ann", _objective("Track laptops", "confirmed", "someone-else"))
    assert saved.json()["spec"]["objective"]["confirmed_by"] == "ann"
    # An editor can neither rewrite nor quietly downgrade what was confirmed...
    assert team("ed", _objective("Something else", "confirmed", "ann")).status_code == 403
    assert team("ed", _objective("Something else", "proposed")).status_code == 403
    # ...but can still edit everything else around it.
    assert team("ed", lambda s: s["metadata"].update(tags=["hr"])).status_code == 200


def test_second_approver(client: TestClient, team: Callable[..., Any]) -> None:
    client.put(
        "/api/v1/org/access",
        json={"access": {"require_second_approver": True}},
        headers={**headers("boss", "org-admin"), "If-Match": '"v0"'},
    )
    alone = team("ann", _objective("Track laptops", "confirmed", "ann"))
    assert alone.json()["type"] == "urn:workspace:error:second-approver-required"
    assert team("ann", _objective("Track laptops", "proposed")).status_code == 200
    assert team("ann", _objective("Track laptops", "confirmed", "ann")).status_code == 403
    # Changing the wording while confirming makes the approver the author again.
    assert team("bob", _objective("Track phones", "confirmed", "bob")).status_code == 403
    assert team("bob", _objective("Track laptops", "confirmed", "bob")).status_code == 200


def test_requesters_cannot_confirm_their_own_ai_proposals(app: FastAPI, client: TestClient) -> None:
    answer = {"is_application_request": True, "objective": "Track laptops."}
    app.state.model_runtime = ModelRuntime("f:m", "f", "m", Capabilities(remote=False), lambda: FakeProvider([answer]))
    client.put(
        "/api/v1/org/access",
        json={"access": {"require_second_approver": True}},
        headers={**headers("boss", "org-admin"), "If-Match": '"v0"'},
    )
    pid = client.post("/api/v1/projects", json={"name": "P"}, headers=headers("owner")).json()["id"]
    base = f"/api/v1/projects/{pid}"
    for user, role in (("ed", "editor"), ("ann", "approver")):
        client.put(f"{base}/members/{user}", json={"role": role}, headers=headers("owner"))
    run = client.post(f"{base}/runs", json={"message": "laptops"}, headers=headers("ann")).json()
    url = f"{base}/runs/{run['id']}/apply"
    body = {"decisions": [{"proposal_id": "p-objective", "decision": "confirm"}]}
    match = {"If-Match": '"r1"'}
    assert client.post(url, json=body, headers=headers("ed") | match).json()["type"].endswith("forbidden")
    assert client.post(url, json=body, headers=headers("ann") | match).json()["type"].endswith("approver-required")
    assert client.post(url, json=body, headers=headers("owner") | match).status_code == 200
