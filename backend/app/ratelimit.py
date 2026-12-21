"""In-memory sliding-window rate limits per client IP.

Per API instance: with several instances behind a load balancer each keeps its own counts, so
the effective limit is multiplied by the number of instances (docs/security.md).
"""

import math
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

from app.config import Settings

ANALYSIS_PATH = re.compile(r"^/api/failure-groups/[^/]+/analysis/?$")


@dataclass(frozen=True)
class Rule:
    bucket: str
    limit: int
    window_seconds: int


def rule_for(method: str, path: str, settings: Settings) -> Rule | None:
    """Every /api request falls in exactly one bucket; liveness probes are exempt."""
    if not path.startswith("/api/") or path == "/api/health":
        return None
    if method == "POST" and path.rstrip("/") == "/api/auth/login":
        return Rule("login", settings.RATE_LIMIT_LOGIN_PER_15_MIN, 15 * 60)
    if method == "POST" and ANALYSIS_PATH.match(path):
        return Rule("analysis", settings.RATE_LIMIT_ANALYSIS_PER_HOUR, 60 * 60)
    return Rule("api", settings.RATE_LIMIT_API_PER_MINUTE, 60)


class SlidingWindowLimiter:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, rule: Rule, client: str) -> int | None:
        """Record a request; return the seconds to wait if it is over the limit (not recorded)."""
        now = self._clock()
        key = (rule.bucket, client)
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - rule.window_seconds:
                hits.popleft()
            if len(hits) >= rule.limit:
                return max(1, math.ceil(hits[0] + rule.window_seconds - now))
            hits.append(now)
            if len(self._hits) > 10_000:
                self._prune(now)
            return None

    def _prune(self, now: float) -> None:
        # Forget clients with no request in the last hour (the longest window).
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= now - 3600]:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()
