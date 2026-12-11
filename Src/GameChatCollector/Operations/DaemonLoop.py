"""Control logic of the collector daemon: runs stages in cycles, isolates their errors, pauses exhausted stages and stops gracefully."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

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
    # work is still waiting, so the loop starts the next cycle after a short pause instead of the idle sleep
    has_more_work: bool = False


class DaemonPhase(StrEnum):
    """What the daemon is doing right now."""

    RUNNING = "RUNNING"
    WAITING = "WAITING"
    STOPPED = "STOPPED"


@dataclass(frozen=True)
class DaemonStatus:
    """Snapshot of the loop sent to observers such as the tray icon."""

    phase: DaemonPhase
    cycle: int
    # the stage being run (RUNNING only)
    stage: str | None = None
    # stages backing off because a source refused us (bot check)
    blocked_stages: tuple[str, ...] = ()


@dataclass(frozen=True)
class DaemonStage:
    """A named unit of work run once per cycle."""

    name: str
    run: Callable[[], StageOutcome]
    # name of a stage whose block also pauses this one (they share the same source, so requests during a block prolong it)
    paused_while_blocked: str | None = None


class DaemonLoop:
    """Repeats stages until a stop is requested or the time limit passes; a failing stage never ends the loop."""

    def __init__(
        self,
        stages: list[DaemonStage],
        interval_seconds: float,
        wait: Callable[[float], bool],
        max_hours: float | None = None,
        blocked_backoff: timedelta = timedelta(hours=1),
        max_blocked_backoff: timedelta = timedelta(hours=4),
        clock: Callable[[], datetime] | None = None,
        observer: Callable[[DaemonStatus], None] | None = None,
        busy_interval_seconds: float = 10,
    ) -> None:
        """Creates a loop.

        Args:
            stages: Stages in execution order.
            interval_seconds: Sleep between cycles.
            wait: Sleeps for the given seconds and returns True if a stop was requested meanwhile (for example threading.Event.wait).
            max_hours: Stops after this many hours of running; None runs until stopped.
            blocked_backoff: How long a blocked stage is skipped after its first block; it doubles with each consecutive block.
            max_blocked_backoff: Upper limit of the doubled backoff.
            clock: Optional clock (for tests).
            observer: Called with a DaemonStatus whenever the phase or stage changes.
            busy_interval_seconds: Pause between cycles when a stage reported more waiting work.
        """
        self._stages = stages
        self._interval_seconds = interval_seconds
        self._wait = wait
        self._max_hours = max_hours
        self._blocked_backoff = blocked_backoff
        self._max_blocked_backoff = max_blocked_backoff
        self._consecutive_blocks: dict[str, int] = {}
        self._clock = clock or (lambda: datetime.now(UTC))
        self._observer = observer
        self._busy_interval_seconds = busy_interval_seconds
        self._has_more_work = False
        self._suspended_until: dict[str, datetime] = {}
        self._blocked_stages: set[str] = set()
        self._is_stop_requested = False
        self._cycle = 0

    def request_stop(self) -> None:
        """Asks the loop to finish the current stage and exit."""
        self._is_stop_requested = True

    def run(self) -> int:
        """Runs cycles until stopped or out of time and returns the number of cycles started."""
        started = self._clock()
        deadline = started + timedelta(hours=self._max_hours) if self._max_hours is not None else None
        while not self._is_over(deadline):
            self._cycle += 1
            LOGGER.info("cycle %d started", self._cycle)
            self._has_more_work = False
            for stage in self._stages:
                if self._is_over(deadline):
                    break
                self._run_stage(stage)
            if self._is_over(deadline):
                break
            self._notify(DaemonPhase.WAITING)
            if self._wait(self._busy_interval_seconds if self._has_more_work else self._interval_seconds):
                self._is_stop_requested = True
        LOGGER.info("daemon stopped after %d cycles", self._cycle)
        self._notify(DaemonPhase.STOPPED)
        return self._cycle

    def _notify(self, phase: DaemonPhase, stage: str | None = None) -> None:
        """Sends the current status to the observer; an observer error never stops collection."""
        if self._observer is None:
            return
        try:
            self._observer(DaemonStatus(phase, self._cycle, stage, tuple(sorted(self._blocked_stages))))
        except Exception:
            LOGGER.exception("status observer failed")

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
        if stage.paused_while_blocked in self._blocked_stages:
            LOGGER.info("%s: paused while %s is blocked", stage.name, stage.paused_while_blocked)
            return
        self._suspended_until.pop(stage.name, None)
        self._blocked_stages.discard(stage.name)
        self._notify(DaemonPhase.RUNNING, stage.name)
        try:
            outcome = stage.run()
        except Exception:
            LOGGER.exception("%s: failed, continuing with the next stage", stage.name)
            return
        LOGGER.info("%s: %s", stage.name, outcome.summary)
        self._has_more_work = self._has_more_work or outcome.has_more_work
        if not outcome.is_blocked:
            self._consecutive_blocks.pop(stage.name, None)
        if outcome.is_budget_exhausted:
            self._suspended_until[stage.name] = find_next_reset(now)
        elif outcome.is_blocked:
            self._suspended_until[stage.name] = now + self._find_blocked_backoff(stage.name)
            self._blocked_stages.add(stage.name)

    def _find_blocked_backoff(self, stage_name: str) -> timedelta:
        """Counts one more consecutive block of the stage and returns its doubled, capped backoff."""
        blocks = self._consecutive_blocks.get(stage_name, 0) + 1
        self._consecutive_blocks[stage_name] = blocks
        return min(self._blocked_backoff * (1 << (blocks - 1)), self._max_blocked_backoff)
