"""In-memory sliding-window limiter, so a public chat cannot run up the bill."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from threading import Lock

_SWEEP_AT_KEYS = 10_000


class SlidingWindowLimiter:
    """Allow at most `limit` hits per key inside `window`. State lives in this process."""

    def __init__(self, *, limit: int, window: timedelta, clock: Callable[[], datetime]) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._hits: dict[str, list[datetime]] = {}
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            if len(self._hits) >= _SWEEP_AT_KEYS:
                self._sweep(now)
            recent = [hit for hit in self._hits.get(key, []) if now - hit < self._window]
            if len(recent) >= self._limit:
                self._hits[key] = recent
                return False
            recent.append(now)
            self._hits[key] = recent
            return True

    def _sweep(self, now: datetime) -> None:
        stale = [
            key
            for key, hits in self._hits.items()
            if not any(now - hit < self._window for hit in hits)
        ]
        for key in stale:
            del self._hits[key]
