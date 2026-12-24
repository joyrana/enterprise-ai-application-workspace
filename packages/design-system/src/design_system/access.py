"""Who may do what in a generated app, from the specification's authorization rules (ADR-0025).

The rules decide access per resource. A resource that at least one rule names is closed: only
the roles its rules list may act on it. A resource that no rule names is open to everyone who
is signed in, which is reported so that it is a choice and not an accident.

A rule the generator cannot carry out exactly is never softened. Its grant is left out, and if
someone confirmed the rule, generation stops until it is changed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from appspec import ApplicationSpec
from appspec.common import ItemStatus
from appspec.model import AuthorizationRule

from .ir import Screen
from .validate import UiIssue

#: What generated screens and the generated API contract can guard.
ACTIONS = ("create", "read", "update", "delete")

Need = tuple[str, str]


@dataclass(frozen=True)
class AccessModel:
    #: resource id (entity or screen) -> action -> role ids, for closed resources only.
    rules: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    issues: list[UiIssue] = field(default_factory=list)

    def roles(self, resource: str, action: str) -> list[str] | None:
        """The roles that may do this, or None when everyone who is signed in may."""
        rule = self.rules.get(resource)
        return None if rule is None else rule.get(action, [])


def _resource(spec: ApplicationSpec, name: str) -> str | None:
    wanted = name.strip().casefold()
    names = [(e.id, e.name) for e in spec.entities] + [(s.id, s.name) for s in spec.screens]
    matches = {i for i, label in names if wanted in (i.casefold(), label.casefold())}
    return matches.pop() if len(matches) == 1 else None


def _problem(rule: AuthorizationRule, resource: str | None) -> tuple[str, str] | None:
    if resource is None:
        return (
            "authorization-unknown-resource",
            f"Access rule '{rule.id}' names '{rule.resource}', which is not exactly one data entity or screen.",
        )
    if rule.condition:
        return (
            "authorization-condition",
            f"Access rule '{rule.id}' applies only when '{rule.condition}'. "
            "Conditions cannot be generated, so its permission is left out.",
        )
    return None


def derive_access(spec: ApplicationSpec) -> AccessModel:
    rules: dict[str, dict[str, list[str]]] = {}
    issues: list[UiIssue] = []
    entities = {e.id for e in spec.entities}
    for index, rule in enumerate(spec.authorization):
        path = f"/authorization/{index}"
        resource = _resource(spec, rule.resource)
        if resource is not None:
            rules.setdefault(resource, {})
        problem = _problem(rule, resource)
        if problem is not None:
            confirmed = rule.status is ItemStatus.CONFIRMED
            issues.append(
                UiIssue(path=path, code=problem[0], severity="error" if confirmed else "warning", message=problem[1])
            )
            continue
        assert resource is not None
        for action in rule.actions:
            if action in ACTIONS and (resource in entities or action == "read"):
                roles = rules[resource].setdefault(action, [])
                if rule.role_id not in roles:
                    roles.append(rule.role_id)
            else:
                issues.append(
                    UiIssue(
                        path=path,
                        code="authorization-action-not-generated",
                        severity="warning",
                        message=f"Access rule '{rule.id}' allows '{action}' on '{resource}', "
                        "but the generated app has no such action.",
                    )
                )
    for granted in rules.values():
        for roles in granted.values():
            roles.sort()
    if rules:
        issues += [
            UiIssue(
                path=f"/entities/{index}",
                code="entity-without-access-rule",
                severity="warning",
                message=f"No access rule names '{entity.id}', so everyone who is signed in can read and change it.",
            )
            for index, entity in enumerate(spec.entities)
            if entity.id not in rules
        ]
    return AccessModel(rules=rules, issues=issues)


def screen_needs(screen: Screen, access: AccessModel) -> list[Need]:
    """Permissions that open a screen: any one of them is enough. Empty means everyone."""
    ref = screen.source.ref
    if screen.source.kind == "entity-list":
        needs: list[Need] = [(ref, "read")]
    elif screen.source.kind == "entity-form":
        needs = [(ref, "create"), (ref, "update")]
    else:
        needs = [(ref, "read")]
    return needs if ref in access.rules else []
