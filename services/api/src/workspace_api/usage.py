"""Model usage per tenant and day, and the daily token limit (ADR-0024)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .auth import Principal
from .db import UsageDaily
from .errors import TokenLimitReached


def _today() -> date:
    return datetime.now(UTC).date()


def record(session: Session, tenant_id: str, *, tokens: int, cost_usd: float | None) -> None:
    """Add a finished run to today's total. The caller commits, together with the run's result."""
    values: dict[str, Any] = {"runs": 1, "tokens": tokens, "cost_usd": Decimal(str(cost_usd or 0))}
    statement = insert(UsageDaily).values(tenant_id=tenant_id, day=_today(), **values)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UsageDaily.tenant_id, UsageDaily.day],
            set_={name: getattr(UsageDaily, name) + statement.excluded[name] for name in values},
        )
    )


def used_today(session: Session, tenant_id: str) -> int:
    used = session.scalar(
        select(UsageDaily.tokens).where(UsageDaily.tenant_id == tenant_id, UsageDaily.day == _today())
    )
    return int(used or 0)


def daily_limit(session: Session) -> int:
    return int(session.info.get("daily_token_limit", 0))


def limit_problem(session: Session, tenant_id: str) -> str | None:
    """Why the tenant may not start another AI run today, or None.

    A run's tokens are known only when it ends, so the last runs of a day can pass the limit by
    what they use: at most the active-run limit times one run's budget.
    """
    limit = daily_limit(session)
    if limit and used_today(session, tenant_id) >= limit:
        return f"Your organization has used its {limit:,} AI tokens for today. The limit resets at midnight UTC."
    return None


def check_limit(session: Session, principal: Principal) -> None:
    problem = limit_problem(session, principal.tenant_id)
    if problem is not None:
        now = datetime.now(UTC)
        midnight = datetime.combine(now.date() + timedelta(days=1), time(), UTC)
        raise TokenLimitReached(problem, retry_after_s=int((midnight - now).total_seconds()) + 1)


def history(session: Session, principal: Principal, days: int = 30) -> list[UsageDaily]:
    since = _today() - timedelta(days=days - 1)
    return list(
        session.scalars(
            select(UsageDaily)
            .where(UsageDaily.tenant_id == principal.tenant_id, UsageDaily.day >= since)
            .order_by(UsageDaily.day.desc())
        )
    )
