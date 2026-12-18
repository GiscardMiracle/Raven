"""In-memory sliding-window rate limiter.

State lives in the process memory, so it resets on restart. That is fine for
Raven: the goal is to stop a runaway client, not to bill anyone.
"""

import time
from collections import deque
from collections.abc import Callable, Hashable


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[Hashable, deque[float]] = {}

    def allow(self, key: Hashable, limit: int, per: float = 60.0) -> bool:
        """Record a hit for `key` and say whether it stays within `limit` hits per `per` seconds."""
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - per:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True
