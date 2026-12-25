from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from appspec import load_spec
from codegen_angular import generate_project as generate_angular
from codegen_react import generate_project as generate_react
from design_system import get_contract

EXAMPLE = Path(__file__).resolve().parents[2] / "application-spec" / "examples" / "finance-operations.json"


@pytest.mark.parametrize(("generate", "contract"), [(generate_react, "fluent2"), (generate_angular, "material3")])
def test_rules_the_app_does_not_implement_are_reported(generate: Any, contract: str) -> None:
    raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    provenance = raw["entities"][0]["provenance"]
    raw["authorization"] = [
        {
            "id": "approver-only",
            "role_id": raw["roles"][0]["id"],
            "resource": raw["entities"][0]["id"],
            "actions": ["read"],
            "provenance": provenance,
        }
    ]
    raw["business_rules"] = [{"id": "limit", "statement": "Two approvers above 10000", "provenance": provenance}]
    codes = {w.code for w in generate(load_spec(raw), get_contract(contract), spec_revision=1).warnings}
    assert {"authorization-not-enforced", "business-rule-not-implemented"} <= codes
