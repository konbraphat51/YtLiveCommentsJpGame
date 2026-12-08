"""The broadcast period the pipeline collects (Config/CollectionWindow.yaml) and its newest-first processing order."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from GameChatCollector.Domain.Video import Video

WINDOW_ZONE = ZoneInfo("Asia/Tokyo")


class CollectionWindowSettings(BaseModel):
    """Typed model of Config/CollectionWindow.yaml; dates are Japan dates and both ends are inclusive."""

    model_config = ConfigDict(frozen=True)

    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def _validate_order(self) -> CollectionWindowSettings:
        """Checks that the window is not empty."""
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date is after end_date")
        return self


class CollectionWindow:
    """Half-open time range [start, end) of broadcasts to collect; an unset end is open."""

    def __init__(self, start: datetime | None, end: datetime | None) -> None:
        """Creates the window from aware datetimes (None means unbounded on that side)."""
        self.start = start
        self.end = end

    @classmethod
    def unbounded(cls) -> CollectionWindow:
        """Returns a window that contains every time."""
        return cls(None, None)

    @classmethod
    def from_settings(cls, settings: CollectionWindowSettings) -> CollectionWindow:
        """Converts inclusive Japan dates to [start 00:00 JST, day after end 00:00 JST)."""
        start = datetime.combine(settings.start_date, time(), WINDOW_ZONE) if settings.start_date else None
        end = datetime.combine(settings.end_date + timedelta(days=1), time(), WINDOW_ZONE) if settings.end_date else None
        return cls(start, end)

    @classmethod
    def load(cls, path: Path) -> CollectionWindow:
        """Loads the window file; a missing file means unbounded."""
        if not path.exists():
            return cls.unbounded()
        with path.open(encoding="utf-8") as file:
            return cls.from_settings(CollectionWindowSettings.model_validate(yaml.safe_load(file) or {}))

    def contains(self, moment: datetime | None) -> bool:
        """Tells whether a time is inside the window; an unknown time counts as inside until metadata says otherwise."""
        if moment is None:
            return True
        return (self.start is None or moment >= self.start) and (self.end is None or moment < self.end)

    def accepts_new_uploads(self, now: datetime) -> bool:
        """Tells whether uploads made from now on can fall inside the window (its end is open or still ahead)."""
        return self.end is None or now < self.end

    def contains_video(self, video: Video) -> bool:
        """Tells whether a video's broadcast time (actual start, else publication) is inside the window."""
        return self.contains(broadcast_time(video))

    def select(self, videos: Iterable[Video]) -> list[Video]:
        """Returns the videos inside the window, newest broadcast first (the collection runs backwards from the end)."""
        inside = [v for v in videos if self.contains_video(v)]
        return sorted(inside, key=lambda v: (broadcast_time(v) or datetime.max.replace(tzinfo=WINDOW_ZONE), v.video_id), reverse=True)


def broadcast_time(video: Video) -> datetime | None:
    """Returns when a video was broadcast: actual start if known, else its publication time."""
    return video.actual_start or video.published_at
