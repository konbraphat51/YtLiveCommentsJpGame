"""Collection-side records: cohort channels, tracked videos and their state machine (Docs/SystemDesign.md section 4.1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class VideoState(StrEnum):
    """Where a video is in the collection pipeline."""

    DISCOVERED = "DISCOVERED"
    UPCOMING = "UPCOMING"
    LIVE = "LIVE"
    ENDED = "ENDED"
    CHAT_FETCHED = "CHAT_FETCHED"
    NORMALIZED = "NORMALIZED"
    ATTRIBUTED = "ATTRIBUTED"
    UNAVAILABLE = "UNAVAILABLE"
    SKIPPED = "SKIPPED"


class CaptureMode(StrEnum):
    """How the chat of a video was captured."""

    REPLAY = "REPLAY"
    LIVE = "LIVE"


@dataclass(frozen=True)
class CohortChannel:
    """A channel that is collected, with its curated attributes from Config/Channels.csv."""

    channel_id: str
    title: str
    subscriber_count: int | None
    policy_version: str
    reference_date: str
    group_name: str | None = None
    is_vtuber: bool | None = None
    tags: tuple[str, ...] = ()
    is_active: bool = True

    @property
    def uploads_playlist_id(self) -> str:
        """The uploads playlist ID, derived from the channel ID without an API call."""
        return "UU" + self.channel_id[2:]


@dataclass
class Video:
    """One tracked video and everything the pipeline has learned about it."""

    video_id: str
    channel_id: str
    state: VideoState
    discovered_at: datetime
    title: str = ""
    description: str = ""
    published_at: datetime | None = None
    scheduled_start: datetime | None = None
    actual_start: datetime | None = None
    actual_end: datetime | None = None
    category_id: int | None = None
    game_card_channel_id: str | None = None
    game_card_title: str | None = None
    is_chat_replay_available: bool | None = None
    capture_mode: CaptureMode | None = None
    metadata_fetched_at: datetime | None = None
    final_metadata_at: datetime | None = None
    skip_reason: str | None = None
    discovery_source: str = "rss"

    @property
    def duration_ms(self) -> int | None:
        """Length of the finished stream in milliseconds, or None while it is not finished."""
        if self.actual_start is None or self.actual_end is None:
            return None
        return int((self.actual_end - self.actual_start).total_seconds() * 1000)
