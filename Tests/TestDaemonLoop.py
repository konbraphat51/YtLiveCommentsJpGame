"""Tests of the daemon loop control with fake stages and a fake clock (no network, no sleeping)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from GameChatCollector.Operations.DaemonLoop import DaemonLoop, DaemonPhase, DaemonStage, DaemonStatus, StageOutcome

START = datetime(2026, 12, 8, 12, tzinfo=UTC)


class FakeTime:
    """Clock advanced only by wait(); stops the loop after a number of waits."""

    def __init__(self, stop_after_waits: int | None = None) -> None:
        self.now = START
        self.waits = 0
        self._stop_after_waits = stop_after_waits

    def clock(self) -> datetime:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.now += timedelta(seconds=seconds)
        self.waits += 1
        return self._stop_after_waits is not None and self.waits >= self._stop_after_waits


class CountingStage:
    """Counts runs and returns scripted outcomes (the last one repeats)."""

    def __init__(self, *outcomes: StageOutcome | Exception) -> None:
        self.runs = 0
        self._outcomes = outcomes or (StageOutcome("ok"),)

    def run(self) -> StageOutcome:
        outcome = self._outcomes[min(self.runs, len(self._outcomes) - 1)]
        self.runs += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def build_loop(time: FakeTime, stages: list[DaemonStage], max_hours: float | None = None) -> DaemonLoop:
    return DaemonLoop(stages, 600, time.wait, max_hours=max_hours, clock=time.clock)


def test_stops_when_wait_reports_a_stop_request() -> None:
    time = FakeTime(stop_after_waits=3)
    stage = CountingStage()

    cycles = build_loop(time, [DaemonStage("a", stage.run)]).run()

    assert cycles == 3 and stage.runs == 3


def test_a_failing_stage_does_not_block_later_stages() -> None:
    time = FakeTime(stop_after_waits=2)
    broken, healthy = CountingStage(RuntimeError("boom")), CountingStage()

    build_loop(time, [DaemonStage("broken", broken.run), DaemonStage("healthy", healthy.run)]).run()

    assert broken.runs == 2 and healthy.runs == 2


def test_exhausted_stage_is_skipped_until_the_pacific_day_resets() -> None:
    # 12:00 UTC is 04:00 Pacific; the reset is at 08:00 UTC, i.e. 20 hours later
    time = FakeTime()
    exhausted = CountingStage(StageOutcome("out of quota", is_budget_exhausted=True))
    loop = build_loop(time, [DaemonStage("backfill", exhausted.run)], max_hours=22)

    loop.run()

    # one run at the start, none for 20 h, one right after the reset
    assert exhausted.runs == 2


def test_blocked_stage_backs_off_longer_after_each_consecutive_block() -> None:
    time = FakeTime()
    blocked = CountingStage(StageOutcome("blocked", is_blocked=True))

    build_loop(time, [DaemonStage("metadata", blocked.run)], max_hours=12).run()

    # runs at 0 h, 1 h, 3 h, 7 h and 11 h (backoff 1, 2, 4, then capped at 4 h)
    assert blocked.runs == 5


def test_a_successful_run_resets_the_backoff() -> None:
    time = FakeTime()
    flaky = CountingStage(StageOutcome("blocked", is_blocked=True), StageOutcome("ok"), StageOutcome("blocked", is_blocked=True))

    build_loop(time, [DaemonStage("chat", flaky.run)], max_hours=2.5).run()

    # blocked at 0 h, ok at 1 h, blocked at 1 h 10 m (backoff 1 h again, not 2 h), run at 2 h 10 m
    assert flaky.runs == 4


def test_paired_stage_pauses_while_its_partner_is_blocked() -> None:
    time = FakeTime()
    chat = CountingStage(StageOutcome("blocked", is_blocked=True), StageOutcome("ok"))
    frames = CountingStage()

    build_loop(time, [DaemonStage("chat", chat.run), DaemonStage("frames", frames.run, paused_while_blocked="chat")], max_hours=1.5).run()

    # frames pause from 0 h until chat runs fine again at 1 h, then run every cycle (1 h, 1 h 10 m, 1 h 20 m)
    assert frames.runs == 3


def test_max_hours_ends_the_loop() -> None:
    time = FakeTime()
    stage = CountingStage()

    cycles = build_loop(time, [DaemonStage("a", stage.run)], max_hours=1).run()

    assert cycles == 6


def test_request_stop_ends_the_loop_after_the_current_stage() -> None:
    time = FakeTime()
    holder: list[DaemonLoop] = []

    def stopping() -> StageOutcome:
        holder[0].request_stop()
        return StageOutcome("stopping")

    later = CountingStage()
    loop = build_loop(time, [DaemonStage("first", stopping), DaemonStage("later", later.run)])
    holder.append(loop)

    assert loop.run() == 1
    assert later.runs == 0


@pytest.mark.parametrize("hours", [0.5, 2])
def test_interval_is_waited_between_cycles(hours: float) -> None:
    time = FakeTime()
    build_loop(time, [DaemonStage("a", CountingStage().run)], max_hours=hours).run()
    assert time.now - START == timedelta(hours=hours)


def test_wait_for_stop_returns_early_when_the_event_is_set() -> None:
    from threading import Event

    from GameChatCollector.DaemonCli import wait_for_stop

    event = Event()
    event.set()
    assert wait_for_stop(event, 30) is True


def test_observer_sees_running_waiting_blocked_and_stopped() -> None:
    statuses: list[DaemonStatus] = []
    stages = [DaemonStage("chat", lambda: StageOutcome("ok")), DaemonStage("metadata", lambda: StageOutcome("blocked", is_blocked=True))]
    loop = DaemonLoop(stages, 0, lambda seconds: True, observer=statuses.append, clock=lambda: START)
    loop.run()
    assert [(s.phase, s.stage) for s in statuses] == [(DaemonPhase.RUNNING, "chat"), (DaemonPhase.RUNNING, "metadata"), (DaemonPhase.WAITING, None), (DaemonPhase.STOPPED, None)]
    assert statuses[2].blocked_stages == ("metadata",)


def test_a_failing_observer_never_stops_collection() -> None:
    def explode(status: DaemonStatus) -> None:
        raise RuntimeError("tray gone")

    loop = DaemonLoop([DaemonStage("chat", lambda: StageOutcome("ok"))], 0, lambda seconds: True, observer=explode, clock=lambda: START)
    assert loop.run() == 1


def test_waiting_work_shortens_the_pause_between_cycles() -> None:
    time = FakeTime(stop_after_waits=2)
    stage = CountingStage(StageOutcome("busy", has_more_work=True), StageOutcome("idle"))
    DaemonLoop([DaemonStage("chat", stage.run)], 600, time.wait, clock=time.clock, busy_interval_seconds=10).run()
    assert time.now == START + timedelta(seconds=10 + 600)
