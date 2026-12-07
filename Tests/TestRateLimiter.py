"""Tests of the shared rate limiter with a fake clock."""

from __future__ import annotations

from GameChatCollector.Operations.RateLimiter import RateLimiter


def test_waits_only_for_the_remaining_interval() -> None:
    now = [100.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(1.0, sleep=sleep, monotonic=lambda: now[0])
    limiter.wait()
    assert sleeps == []
    now[0] += 0.4
    limiter.wait()
    # at least the remaining 0.6 s, at most 0.6 s plus half an interval of jitter
    assert len(sleeps) == 1 and 0.6 <= sleeps[0] <= 1.1
    now[0] += 5.0
    limiter.wait()
    assert len(sleeps) == 1
