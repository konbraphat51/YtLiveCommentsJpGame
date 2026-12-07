"""Records of game attribution: games, evidence and the time segments that label chat (Docs/SystemDesign.md section 5)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class AttributionSource(IntEnum):
    """Evidence sources; a smaller value has higher priority."""

    MANUAL = 1
    CHAPTER = 2
    VISION = 3
    GAME_CARD = 4
    TITLE = 5


class LabelType(StrEnum):
    """What a segment says about its time range."""

    GAME = "GAME"
    NON_GAME = "NON_GAME"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Game:
    """A canonical game; game_id is "yt:<topic channel ID>" for games known from a game card, else "g:<slug>"."""

    game_id: str
    canonical_title_ja: str
    canonical_title_en: str | None = None
    yt_topic_channel_id: str | None = None


@dataclass(frozen=True)
class Evidence:
    """One signal about a video; start_ms/end_ms are None when it covers the whole video."""

    source: AttributionSource
    label_type: LabelType
    game_id: str | None
    confidence: float
    evidence: str
    start_ms: int | None = None
    end_ms: int | None = None


@dataclass(frozen=True)
class GameSegment:
    """A labeled time range [start_ms, end_ms) of one video."""

    video_id: str
    start_ms: int
    end_ms: int
    label_type: LabelType
    game_id: str | None
    source: AttributionSource | None
    identity_source: AttributionSource | None
    confidence: float
    has_conflict: bool
    evidence: str
    resolver_version: str
