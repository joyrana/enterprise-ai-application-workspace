"""Specification sections that a generated app does not implement.

A person who writes "only approvers may edit" must not receive an app that silently lets
everyone edit. Until a generator implements a section, every item in it is reported as a
warning next to the generated code.
"""

from __future__ import annotations

from appspec import ApplicationSpec

from .validate import UiIssue

_SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("authorization", "authorization-not-enforced", "Access rule '{id}' is not enforced by the generated app."),
    (
        "business_rules",
        "business-rule-not-implemented",
        "Business rule '{id}' is not implemented in the generated app.",
    ),
    ("integrations", "integration-not-implemented", "Integration '{id}' is not implemented in the generated app."),
)


def unenforced_sections(spec: ApplicationSpec) -> list[UiIssue]:
    return [
        UiIssue(path=f"/{section}/{index}", code=code, severity="warning", message=text.format(id=item.id))
        for section, code, text in _SECTIONS
        for index, item in enumerate(getattr(spec, section))
    ]
