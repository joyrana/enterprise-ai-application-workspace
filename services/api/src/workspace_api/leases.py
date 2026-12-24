"""Leases: how a worker owns a run or a build, and how others take over when it disappears (ADR-0020).

A worker claims a row by writing a random token and an expiry time, and a heartbeat thread keeps
extending the expiry while the work goes on. Results are stored only while the token still
matches, so a worker that lost its lease (paused, partitioned, too slow) can never overwrite
what happened after it.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import ColumnElement, func, select, text, update
from sqlalchemy.orm import Session

from .db import ALL_TENANTS, Build, Database, WorkflowRun

log = logging.getLogger("workspace_api.leases")

LEASE = timedelta(seconds=60)
HEARTBEAT_S = 15.0
#: Rows claimed before leases existed have no expiry; no run or build of theirs could take longer.
_NO_LEASE = timedelta(minutes=10)

Leased = type[WorkflowRun] | type[Build]


@dataclass(frozen=True)
class Claim:
    id: uuid.UUID
    token: uuid.UUID


def expired(model: Leased) -> ColumnElement[bool]:
    """A running row whose worker stopped renewing it."""
    fallback = func.coalesce(model.started_at, model.created_at) + _NO_LEASE
    return (model.status == "running") & (func.coalesce(model.lease_expires_at, fallback) < func.now())


def held(model: Leased, claim: Claim) -> ColumnElement[bool]:
    return (model.id == claim.id) & (model.lease_token == claim.token) & (model.status == "running")


def claim_values(model: Leased, token: uuid.UUID, worker: str) -> dict[str, Any]:
    return {
        "status": "running",
        "started_at": func.now(),
        "lease_token": token,
        "lease_expires_at": func.now() + LEASE,
        "attempts": model.attempts + 1,
        "worker": worker[:128],
    }


def lock_tenant(session: Session, kind: str, tenant_id: str) -> None:
    """Serialize "count, then insert" for one tenant until the transaction ends."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"{kind}:{tenant_id}"})


def still_held(session: Session, model: Leased, claim: Claim) -> bool:
    """Lock the row if this claim still owns it. Call in the transaction that stores the result."""
    return session.execute(select(model.id).where(held(model, claim)).with_for_update()).first() is not None


@contextmanager
def heartbeat(
    db: Database, model: Leased, claim: Claim, max_s: float, interval_s: float = HEARTBEAT_S
) -> Iterator[None]:
    """Renew the lease while the body runs, for at most ``max_s`` so a hung worker is replaced."""
    stop = threading.Event()

    def renew() -> None:
        for _ in range(max(1, int(max_s / interval_s))):
            if stop.wait(interval_s):
                return
            try:
                with db.new_session(ALL_TENANTS) as session:
                    renewed = session.execute(
                        update(model).where(held(model, claim)).values(lease_expires_at=func.now() + LEASE)
                    )
                    session.commit()
                if renewed.rowcount == 0:  # type: ignore[attr-defined]
                    return
            except Exception:  # the database may be back before the lease runs out
                log.warning("lease renewal failed", extra={"id": str(claim.id)}, exc_info=True)

    thread = threading.Thread(target=renew, name=f"lease-{claim.id}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(5)
