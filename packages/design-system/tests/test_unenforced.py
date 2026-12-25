from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from appspec import load_spec
from codegen_angular import generate_project as generate_angular
from codegen_react import GenerationBlocked
from codegen_react import generate_project as generate_react
from design_system import derive_access, derive_document, get_contract, screen_needs

EXAMPLES = Path(__file__).resolve().parents[2] / "application-spec" / "examples"
GENERATORS = [(generate_react, "fluent2"), (generate_angular, "material3")]
USER = {"source": "user", "actor": "someone"}


def raw() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((EXAMPLES / "finance-operations.json").read_text(encoding="utf-8"))
    return data


def rule(resource: str, *actions: str, confirmed: bool = True, role: str = "analyst", **more: Any) -> dict[str, Any]:
    status = {"status": "confirmed", "confirmed_by": "someone"} if confirmed else {}
    return {
        "id": f"{role}-{'-'.join(actions)}-{resource.lower().replace(' ', '-')}",
        "role_id": role,
        "resource": resource,
        "actions": list(actions),
        "provenance": USER,
        **status,
        **more,
    }


@pytest.mark.parametrize(("generate", "contract"), GENERATORS)
def test_business_rules_the_app_does_not_implement_are_reported(generate: Any, contract: str) -> None:
    spec = raw()
    spec["business_rules"] = [{"id": "limit", "statement": "Two approvers above 10000", "provenance": USER}]
    codes = {w.code for w in generate(load_spec(spec), get_contract(contract), spec_revision=1).warnings}
    assert "business-rule-not-implemented" in codes


@pytest.mark.parametrize(("generate", "contract"), GENERATORS)
@pytest.mark.parametrize(
    ("unusable", "code"),
    [
        (rule("Adjustment", "update", condition="the adjustment is their own"), "authorization-condition"),
        (rule("Ledger", "read"), "authorization-unknown-resource"),
    ],
)
def test_a_confirmed_rule_that_cannot_be_enforced_stops_generation(
    generate: Any, contract: str, unusable: dict[str, Any], code: str
) -> None:
    spec = raw() | {"authorization": [unusable]}
    with pytest.raises(GenerationBlocked) as blocked:
        generate(load_spec(spec), get_contract(contract))
    assert [i.code for i in blocked.value.issues] == [code]

    # Still only proposed: a warning, and the permission is left out rather than granted without its condition.
    spec["authorization"] = [unusable | {"status": "proposed", "confirmed_by": None}]
    project = generate(load_spec(spec), get_contract(contract))
    assert code in {w.code for w in project.warnings}


def test_access_is_closed_as_soon_as_one_rule_names_a_resource() -> None:
    spec = raw() | {
        "authorization": [
            rule("ADJUSTMENT", "read", "approve"),
            rule("adjustment", "read", role="approver-role"),
            rule("adjustment", "update", confirmed=False, condition="before month end"),
        ]
    }
    access = derive_access(load_spec(spec))
    assert access.roles("adjustment", "read") == ["analyst", "approver-role"]
    assert access.roles("adjustment", "update") == []  # the condition cannot be checked, so nobody
    assert access.roles("adjustment", "delete") == []
    assert access.roles("transaction", "delete") is None  # no rule names it: everyone who is signed in
    assert [i.code for i in access.issues] == [
        "authorization-action-not-generated",
        "authorization-condition",
        "entity-without-access-rule",
    ]


def test_a_resource_that_fits_two_things_is_not_guessed() -> None:
    spec = raw()
    spec["screens"][0]["name"] = "Adjustment"
    spec["authorization"] = [rule("Adjustment", "read")]
    assert [i.code for i in derive_access(load_spec(spec)).issues] == ["authorization-unknown-resource"]


def test_screens_need_what_they_let_people_do() -> None:
    spec = raw() | {"screens": [], "navigation": [], "authorization": [rule("adjustment", "read")]}
    loaded = load_spec(spec)
    access = derive_access(loaded)
    assert {s.route: screen_needs(s, access) for s in derive_document(loaded).screens} == {
        "/adjustment": [("adjustment", "read")],
        "/adjustment/new": [("adjustment", "create"), ("adjustment", "update")],
        "/transaction": [],
        "/transaction/new": [],
    }
