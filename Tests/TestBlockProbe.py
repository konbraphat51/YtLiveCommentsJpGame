"""Tests of BlockProbe: a one-item probe precedes the batch only after a block."""

from __future__ import annotations

from GameChatCollector.Operations.BlockProbe import BlockProbe
from GameChatCollector.Stages.ChatCollector import ChatReport


class ScriptedRun:
    """Records (items, workers) calls and returns scripted block flags (the last one repeats)."""

    def __init__(self, *blocked: bool) -> None:
        self.calls: list[tuple[int, int]] = []
        self._blocked = blocked

    def __call__(self, items: int, workers: int) -> ChatReport:
        is_blocked = self._blocked[min(len(self.calls), len(self._blocked) - 1)]
        self.calls.append((items, workers))
        return ChatReport(fetched=0 if is_blocked else items, is_blocked=is_blocked)


def test_runs_the_full_batch_when_nothing_was_blocked() -> None:
    run = ScriptedRun(False)

    report = BlockProbe().collect(run, 100, 2)

    assert run.calls == [(100, 2)] and report.fetched == 100


def test_probes_with_one_item_after_a_block_then_runs_the_rest() -> None:
    run = ScriptedRun(True, False)
    probe = BlockProbe()
    probe.collect(run, 100, 2)

    report = probe.collect(run, 100, 2)

    assert run.calls == [(100, 2), (1, 1), (99, 2)] and report.fetched == 100 and not report.is_blocked


def test_a_blocked_probe_skips_the_batch_and_probes_again_next_time() -> None:
    run = ScriptedRun(True)
    probe = BlockProbe()
    probe.collect(run, 100, 2)

    report = probe.collect(run, 100, 2)
    probe.collect(run, 100, 2)

    assert run.calls == [(100, 2), (1, 1), (1, 1)] and report.is_blocked
