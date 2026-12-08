"""Records and CSV layout shared by the annotation sampler and evaluator (Docs/AnnotationGuide.md)."""

from __future__ import annotations

from dataclasses import dataclass

from GameChatCollector.Domain.Attribution import LabelType

UNKNOWN_STRATUM = "UNKNOWN"

# column order of the annotation CSV; the last six are filled in by the human
COLUMNS = (
    "segment_key",
    "is_calibration",
    "video_url",
    "video_title",
    "channel_title",
    "start",
    "end",
    "predicted_game_title",
    "predicted_game_id",
    "predicted_label_type",
    "predicted_source",
    "gold_label_type",
    "gold_game_title",
    "is_correct",
    "note",
    "annotator",
)


@dataclass(frozen=True)
class SegmentRecord:
    """A stored segment joined with the video, channel and game names a human needs to judge it."""

    video_id: str
    start_ms: int
    end_ms: int
    label_type: LabelType
    game_id: str | None
    game_title: str
    source: str | None
    video_title: str
    channel_title: str

    @property
    def segment_key(self) -> str:
        """Identifier of the segment: video_id:start_ms."""
        return f"{self.video_id}:{self.start_ms}"

    @property
    def stratum(self) -> str:
        """Attribution source of the segment, or UNKNOWN when nothing labeled it."""
        if self.label_type is LabelType.UNKNOWN or self.source is None:
            return UNKNOWN_STRATUM
        return self.source


def format_timestamp(milliseconds: int) -> str:
    """Formats milliseconds as h:mm:ss."""
    seconds = milliseconds // 1000
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
