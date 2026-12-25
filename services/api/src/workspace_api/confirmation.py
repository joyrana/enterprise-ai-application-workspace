"""Server control over what counts as confirmed when a person saves a specification.

``status: confirmed`` carries weight: later AI runs never overwrite a confirmed fact, and an
organization can require confirmed requirements before generating code. So it cannot be a field
anyone types. A save that confirms something, or changes something already confirmed, needs the
approver role, and the server records who did it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from appspec import ApplicationSpec
from appspec.revisions import iter_revisioned, semantic_equal


@dataclass
class Confirmations:
    spec: ApplicationSpec
    #: Newly confirmed paths, with the revision that last changed their content (None: this save).
    added: dict[str, int | None] = field(default_factory=dict)
    #: Confirmed paths this save removes or turns back into proposals.
    withdrawn: list[str] = field(default_factory=list)


def _is_confirmed(node: BaseModel) -> bool:
    return getattr(node, "status", None) == "confirmed"


def _content(node: BaseModel) -> dict[str, Any]:
    return node.model_dump(mode="json", exclude={"revision", "status", "confirmed_by"})


def stamp_confirmations(before: ApplicationSpec, proposed: ApplicationSpec, actor: str) -> Confirmations:
    """A copy of ``proposed`` with server-set ``confirmed_by``, and what the save confirms or withdraws."""
    old = dict(iter_revisioned(before))
    result = Confirmations(spec=proposed.model_copy(deep=True))
    new = dict(iter_revisioned(result.spec))
    for path, node in new.items():
        previous = old.get(path)
        if not _is_confirmed(node) or (previous is not None and semantic_equal(previous, node)):
            continue
        node.confirmed_by = actor  # type: ignore[attr-defined]
        unchanged = previous is not None and _content(previous) == _content(node)
        result.added[path] = previous.revision.updated_in if unchanged else None  # type: ignore[union-attr]
    result.withdrawn = [
        path for path, node in old.items() if _is_confirmed(node) and (path not in new or not _is_confirmed(new[path]))
    ]
    return result
