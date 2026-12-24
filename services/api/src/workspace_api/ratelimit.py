"""Per-person request limits (ADR-0024).

A token bucket per person in each API process: it protects the service from a runaway script or
browser tab. With several API replicas a person gets the limit once per replica. Anonymous
traffic is the ingress's job, because every API route that touches data needs a sign-in.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from .errors import RateLimited

#: Routes that generate or merge a whole project cost more than reading a row.
_EXPENSIVE = ("/code", "/impact", "/ui", "/builds")
EXPENSIVE_COST = 5
MAX_PEOPLE = 10_000


def route_cost(path: str) -> int:
    return EXPENSIVE_COST if any(part in path for part in _EXPENSIVE) else 1


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = per_minute
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: OrderedDict[tuple[str, str], tuple[float, float]] = OrderedDict()

    def check(self, tenant_id: str, user_id: str, cost: int = 1) -> None:
        if self.per_minute <= 0:
            return
        key, now = (tenant_id, user_id), self._clock()
        with self._lock:
            tokens, at = self._buckets.pop(key, (float(self.per_minute), now))
            tokens = min(float(self.per_minute), tokens + (now - at) * self.per_minute / 60)
            allowed = tokens >= cost
            self._buckets[key] = (tokens - cost if allowed else tokens, now)
            while len(self._buckets) > MAX_PEOPLE:
                self._buckets.popitem(last=False)
        if not allowed:
            wait = int((cost - tokens) * 60 / self.per_minute) + 1
            raise RateLimited(f"Too many requests. Try again in {wait} s.", retry_after_s=wait)
