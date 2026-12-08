"""Stage 5: turns raw chat into one Parquet file of normalized, pseudonymized messages per video."""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from GameChatCollector.Domain.Video import CaptureMode, Video, VideoState
from GameChatCollector.Stages.ChatCollector import ARTIFACT_KIND
from GameChatCollector.Storage.AtomicFile import replace_on_success
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.ChatMessageParser import ParsedMessage, parse_replay_line
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor

STAGE = "normalize"
MESSAGE_FIELDS: list[pa.Field[Any]] = [
    pa.field("message_id", pa.string()),
    pa.field("video_id", pa.string()),
    pa.field("video_offset_ms", pa.int64()),
    pa.field("posted_at", pa.timestamp("us", tz="UTC")),
    pa.field("author_key", pa.string()),
    pa.field("message_type", pa.string()),
    pa.field("text", pa.string()),
    pa.field("text_norm", pa.string()),
    pa.field("tokens", pa.list_(pa.string())),
    pa.field("char_len", pa.int32()),
    pa.field("emoji_count", pa.int32()),
    pa.field("emoji_ids", pa.list_(pa.string())),
    pa.field("amount_micros", pa.int64()),
    pa.field("currency", pa.string()),
    pa.field("is_member", pa.bool_()),
    pa.field("member_months", pa.int32()),
    pa.field("is_moderator", pa.bool_()),
    pa.field("is_owner", pa.bool_()),
    pa.field("is_verified", pa.bool_()),
    pa.field("capture_mode", pa.string()),
]
MESSAGE_SCHEMA = pa.schema(MESSAGE_FIELDS)


def read_raw_chat(path: Path) -> Iterator[ParsedMessage]:
    """Yields the messages of a gzipped live_chat file, skipping lines that are not valid JSON."""
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            yield from parse_replay_line(data)


@dataclass
class NormalizeReport:
    """Result of one normalization run."""

    videos: int = 0
    messages: int = 0
    failed: int = 0


class ChatNormalizer:
    """Writes Normalized/Messages/video_id={id}/part-0.parquet and moves the video to NORMALIZED."""

    def __init__(self, collection: CollectionRepository, output_dir: Path, pseudonymizer: AuthorPseudonymizer, features: TextFeatureExtractor, clock: Callable[[], datetime] | None = None, raw_store: RawStore | None = None) -> None:
        """Creates the normalizer.

        Args:
            collection: Collection tables.
            output_dir: Root of Normalized/Messages.
            pseudonymizer: Author ID hasher.
            features: Text feature extractor.
            clock: Optional clock (for tests).
            raw_store: Resolves catalog keys of raw chat files (without it, keys are used as paths).
        """
        self._collection = collection
        self._raw_store = raw_store
        self._output_dir = output_dir
        self._pseudonymizer = pseudonymizer
        self._features = features
        self._clock = clock or (lambda: datetime.now(UTC))

    def output_path(self, video_id: str) -> Path:
        """Returns the Parquet file of a video."""
        return self._output_dir / f"video_id={video_id}" / "part-0.parquet"

    def normalize_pending(self, max_videos: int) -> NormalizeReport:
        """Normalizes up to max_videos CHAT_FETCHED videos."""
        report = NormalizeReport()
        for video in self._collection.list_videos([VideoState.CHAT_FETCHED], max_videos):
            started = self._clock()
            try:
                report.messages += self.normalize(video)
                report.videos += 1
            except (OSError, ValueError) as error:
                self._collection.record_run(video.video_id, STAGE, "FAILED", started, self._clock(), str(error)[:500])
                report.failed += 1
                continue
            video.state = VideoState.NORMALIZED
            self._collection.save_video(video)
            self._collection.record_run(video.video_id, STAGE, "OK", started, self._clock())
        return report

    def normalize(self, video: Video) -> int:
        """Writes the Parquet file of one video and returns its message count."""
        artifact = self._collection.find_artifact(video.video_id, ARTIFACT_KIND)
        if artifact is None:
            raise ValueError(f"no raw chat for {video.video_id}")
        capture_mode = (video.capture_mode or CaptureMode.REPLAY).value
        seen: set[str] = set()
        rows: list[dict[str, Any]] = []
        raw_path = self._raw_store.resolve(artifact) if self._raw_store else Path(artifact)
        for message in read_raw_chat(raw_path):
            if message.message_id in seen:
                continue
            seen.add(message.message_id)
            rows.append(self._to_row(video.video_id, message, capture_mode))
        rows.sort(key=lambda row: (row["video_offset_ms"], row["message_id"]))
        with replace_on_success(self.output_path(video.video_id)) as temporary:
            pq.write_table(pa.Table.from_pylist(rows, schema=MESSAGE_SCHEMA), temporary, compression="zstd")
        return len(rows)

    def _to_row(self, video_id: str, message: ParsedMessage, capture_mode: str) -> dict[str, Any]:
        """Builds one Parquet row."""
        features = self._features.extract(message.text)
        return {
            "message_id": message.message_id,
            "video_id": video_id,
            "video_offset_ms": message.video_offset_ms,
            "posted_at": message.posted_at,
            "author_key": self._pseudonymizer.pseudonymize(message.author_channel_id),
            "message_type": message.message_type.value,
            "text": message.text,
            "text_norm": features.text_norm,
            "tokens": list(features.tokens),
            "char_len": features.char_len,
            "emoji_count": len(message.emoji_ids),
            "emoji_ids": list(message.emoji_ids),
            "amount_micros": message.amount_micros,
            "currency": message.currency,
            "is_member": message.is_member,
            "member_months": message.member_months,
            "is_moderator": message.is_moderator,
            "is_owner": message.is_owner,
            "is_verified": message.is_verified,
            "capture_mode": capture_mode,
        }
