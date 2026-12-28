"""Checks that stored specifications are intact. Run it after a restore (docs/operations).

    python -m workspace_api.verify_data

Every revision's content hash is recomputed from its document, and every project must have its
current revision. Exits with 1 if anything is wrong.
"""

from __future__ import annotations

import json

from sqlalchemy import select

from appspec import content_hash, load_spec

from .config import Settings
from .db import ALL_TENANTS, MAINTENANCE_LIMITS, Database, Project, SpecRevision


def verify(db: Database) -> tuple[int, int, list[str]]:
    problems: list[str] = []
    revisions = 0
    with db.new_session(ALL_TENANTS) as session:
        seen: set[tuple[str, int]] = set()
        for row in session.scalars(select(SpecRevision).execution_options(yield_per=200)):
            revisions += 1
            seen.add((str(row.project_id), row.revision))
            try:
                intact = content_hash(load_spec(row.document)) == row.content_hash
            except ValueError:
                intact = False
            if not intact:
                problems.append(f"project {row.project_id} r{row.revision}: content does not match its hash")
        projects = session.execute(select(Project.id, Project.current_revision)).all()
        for project_id, current in projects:
            if (str(project_id), current) not in seen:
                problems.append(f"project {project_id}: current revision r{current} is missing")
    return len(projects), revisions, problems


def main() -> int:
    db = Database(Settings.from_env(serves_requests=False).database_url, limits=MAINTENANCE_LIMITS)
    try:
        projects, revisions, problems = verify(db)
    finally:
        db.dispose()
    print(json.dumps({"projects": projects, "revisions": revisions, "problems": problems}))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
