"""Keeps requests to YouTube web endpoints (watch pages, RSS) at most one per interval, with random jitter."""

from __future__ import annotations

import random
import time
from collections.abc import Callable


class RateLimiter:
    """Blocks until at least the interval (plus up to half of it as jitter) has passed since the previous request."""

    def __init__(self, min_interval_seconds: float = 1.0, sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic) -> None:
        """Creates a limiter.

        Args:
            min_interval_seconds: Minimum delay between requests.
            sleep: Sleep function (for tests).
            monotonic: Clock function (for tests).
        """
        self._min_interval = min_interval_seconds
        self._sleep = sleep
        self._monotonic = monotonic
        self._last: float | None = None

    def wait(self) -> None:
        """Sleeps as needed, then records the request time."""
        if self._last is not None:
            delay = self._min_interval + random.uniform(0, self._min_interval / 2) - (self._monotonic() - self._last)
            if delay > 0:
                self._sleep(delay)
        self._last = self._monotonic()
