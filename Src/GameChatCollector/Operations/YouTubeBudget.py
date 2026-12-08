"""Shared hourly budget for requests to YouTube itself (watch pages, chat replays, frame clips), to stay below the bot check."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class YouTubeRequestKind(StrEnum):
    """Kinds of YouTube work, each with its own weight in the budget."""

    WATCH_PAGE = "WATCH_PAGE"
    CHAT_VIDEO = "CHAT_VIDEO"
    FRAME_CLIP = "FRAME_CLIP"


class YouTubeBudgetSettings(BaseModel):
    """Typed model of Config/YouTubeBudget.yaml."""

    model_config = ConfigDict(frozen=True)

    hourly_units: int = Field(ge=0)
    costs: dict[YouTubeRequestKind, int]


class YouTubeRequestBudget:
    """Sliding one-hour window of spent units, shared by every stage and worker thread of one process."""

    WINDOW_SECONDS = 3600.0

    def __init__(self, settings: YouTubeBudgetSettings | None, clock: Callable[[], float] = time.monotonic) -> None:
        """Creates the budget; settings None means unlimited."""
        self._settings = settings
        self._clock = clock
        self._spent: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    @classmethod
    def load(cls, path: Path) -> YouTubeRequestBudget:
        """Loads the budget file; a missing file means unlimited."""
        if not path.exists():
            return cls(None)
        with path.open(encoding="utf-8") as file:
            return cls(YouTubeBudgetSettings.model_validate(yaml.safe_load(file)))

    def try_spend(self, kind: YouTubeRequestKind, count: int = 1) -> bool:
        """Spends the units of count requests of a kind if the last hour leaves room; returns False (spending nothing) otherwise."""
        if self._settings is None:
            return True
        units = self._settings.costs[kind] * count
        with self._lock:
            self._forget_old()
            if self._used() + units > self._settings.hourly_units:
                return False
            self._spent.append((self._clock(), units))
            return True

    def remaining(self) -> int | None:
        """Units still available in the current window (None when unlimited)."""
        if self._settings is None:
            return None
        with self._lock:
            self._forget_old()
            return self._settings.hourly_units - self._used()

    def _forget_old(self) -> None:
        """Drops spending older than one hour."""
        cutoff = self._clock() - self.WINDOW_SECONDS
        while self._spent and self._spent[0][0] <= cutoff:
            self._spent.popleft()

    def _used(self) -> int:
        """Units spent within the window."""
        return sum(units for _, units in self._spent)
