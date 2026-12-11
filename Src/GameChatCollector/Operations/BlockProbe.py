"""Gentle restart after a block: one probe item first, the full batch only if the source accepts it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, Self, TypeVar


class BlockableReport(Protocol):
    """Report of a batch run that may end in a block."""

    is_blocked: bool

    def add(self, other: Self) -> None:
        """Adds a later run's counts and flags."""
        ...


ReportT = TypeVar("ReportT", bound=BlockableReport)

# items and workers of the probe run
PROBE_ITEMS = 1


class BlockProbe:
    """Runs a one-item, one-worker probe before the batch whenever the previous run was blocked, so a lasting block is not hit by a parallel burst."""

    def __init__(self) -> None:
        """Creates a probe that expects no block yet."""
        self._was_blocked = False

    def collect(self, run: Callable[[int, int], ReportT], max_items: int, workers: int) -> ReportT:
        """Runs run(items, workers), preceded by a probe if the last run was blocked; returns the combined report.

        Args:
            run: Processes up to the given items with the given parallel workers.
            max_items: Items of the full batch.
            workers: Parallel workers of the full batch.
        """
        if self._was_blocked:
            report = run(PROBE_ITEMS, PROBE_ITEMS)
            if not report.is_blocked:
                report.add(run(max_items - PROBE_ITEMS, workers))
        else:
            report = run(max_items, workers)
        self._was_blocked = report.is_blocked
        return report
