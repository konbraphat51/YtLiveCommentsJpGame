"""Control logic of the collector daemon: runs stages in cycles, isolates their errors, pauses exhausted stages and stops gracefully."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from GameChatCollector.Operations.QuotaBudget import find_next_reset

LOGGER = logging.getLogger("GameChatCollector.Daemon")


@dataclass(frozen=True)
class StageOutcome:
    """What one stage run reports to the loop."""

    summary: str
    # the stage ran out of its quota lane; it is skipped until the Pacific quota day resets
    is_budget_exhausted: bool = False
    # the source refused us (bot check); the stage backs off for a while
    is_blocked: bool = False


@dataclass(frozen=True)
class DaemonStage:
    """A named unit of work run once per cycle."""

    name: str
    run: Callable[[], StageOutcome]


class DaemonLoop:
    """Repeats stages until a stop is requested or the time limit passes; a failing stage never ends the loop."""

    def __init__(
        self,
        stages: list[DaemonStage],
        interval_seconds: float,
        wait: Callable[[float], bool],
        max_hours: float | None = None,
        blocked_backoff: timedelta = timedelta(hours=1),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Creates a loop.

        Args:
            stages: Stages in execution order.
            interval_seconds: Sleep between cycles.
            wait: Sleeps for the given seconds and returns True if a stop was requested meanwhile (for example threading.Event.wait).
            max_hours: Stops after this many hours of running; None runs until stopped.
            blocked_backoff: How long a blocked stage is skipped.
            clock: Optional clock (for tests).
        """
        self._stages = stages
        self._interval_seconds = interval_seconds
        self._wait = wait
        self._max_hours = max_hours
        self._blocked_backoff = blocked_backoff
        self._clock = clock or (lambda: datetime.now(UTC))
        self._suspended_until: dict[str, datetime] = {}
        self._is_stop_requested = False

    def request_stop(self) -> None:
        """Asks the loop to finish the current stage and exit."""
        self._is_stop_requested = True

    def run(self) -> int:
        """Runs cycles until stopped or out of time and returns the number of cycles started."""
        started = self._clock()
        deadline = started + timedelta(hours=self._max_hours) if self._max_hours is not None else None
        cycles = 0
        while not self._is_over(deadline):
            cycles += 1
            LOGGER.info("cycle %d started", cycles)
            for stage in self._stages:
                if self._is_over(deadline):
                    break
                self._run_stage(stage)
            if self._is_over(deadline):
                break
            if self._wait(self._interval_seconds):
                self._is_stop_requested = True
        LOGGER.info("daemon stopped after %d cycles", cycles)
        return cycles

    def _is_over(self, deadline: datetime | None) -> bool:
        """Returns True if a stop was requested or the time limit has passed."""
        return self._is_stop_requested or (deadline is not None and self._clock() >= deadline)

    def _run_stage(self, stage: DaemonStage) -> None:
        """Runs one stage unless it is suspended, logs one summary line and applies its suspension."""
        now = self._clock()
        until = self._suspended_until.get(stage.name)
        if until is not None and now < until:
            LOGGER.info("%s: skipped until %s", stage.name, until.isoformat(timespec="minutes"))
            return
        self._suspended_until.pop(stage.name, None)
        try:
            outcome = stage.run()
        except Exception:
            LOGGER.exception("%s: failed, continuing with the next stage", stage.name)
            return
        LOGGER.info("%s: %s", stage.name, outcome.summary)
        if outcome.is_budget_exhausted:
            self._suspended_until[stage.name] = find_next_reset(now)
        elif outcome.is_blocked:
            self._suspended_until[stage.name] = now + self._blocked_backoff
