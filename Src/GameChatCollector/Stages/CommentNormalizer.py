"""Turns raw comment responses into one Parquet file of normalized, pseudonymized comments per video."""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from GameChatCollector.Stages.CommentCollector import ARTIFACT_KIND
from GameChatCollector.Storage.AtomicFile import replace_on_success
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.CommentRepository import CommentRepository
from GameChatCollector.Storage.RawStore import RawStore
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.CommentParser import ParsedComment, parse_comment_page
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor

STAGE = "normalize_comments"
COMMENT_FIELDS: list[pa.Field[Any]] = [
    pa.field("comment_id", pa.string()),
    pa.field("video_id", pa.string()),
    pa.field("parent_id", pa.string()),
    pa.field("posted_at", pa.timestamp("us", tz="UTC")),
    pa.field("updated_at", pa.timestamp("us", tz="UTC")),
    pa.field("fetched_at", pa.timestamp("us", tz="UTC")),
    pa.field("author_key", pa.string()),
    pa.field("is_owner", pa.bool_()),
    pa.field("text", pa.string()),
    pa.field("text_norm", pa.string()),
    pa.field("tokens", pa.list_(pa.string())),
    pa.field("char_len", pa.int32()),
    pa.field("like_count", pa.int64()),
    pa.field("reply_count", pa.int64()),
]
COMMENT_SCHEMA = pa.schema(COMMENT_FIELDS)


@dataclass
class CommentNormalizeReport:
    """Result of one normalization run."""

    videos: int = 0
    comments: int = 0
    failed: int = 0


class CommentNormalizer:
    """Writes Normalized/Comments/video_id={id}/part-0.parquet; a video without comments gets no file."""

    def __init__(self, collection: CollectionRepository, comments: CommentRepository, raw_store: RawStore, output_dir: Path, pseudonymizer: AuthorPseudonymizer, features: TextFeatureExtractor, clock: Callable[[], datetime] | None = None) -> None:
        """Creates the normalizer.

        Args:
            collection: Collection tables.
            comments: Comment table.
            raw_store: Resolves catalog keys of raw files.
            output_dir: Root of Normalized/Comments.
            pseudonymizer: Author ID hasher, the same as for chat so that authors can be matched.
            features: Text feature extractor.
            clock: Optional clock (for tests).
        """
        self._collection = collection
        self._comments = comments
        self._raw_store = raw_store
        self._output_dir = output_dir
        self._pseudonymizer = pseudonymizer
        self._features = features
        self._clock = clock or (lambda: datetime.now(UTC))

    def output_path(self, video_id: str) -> Path:
        """Returns the Parquet file of a video."""
        return self._output_dir / f"video_id={video_id}" / "part-0.parquet"

    def normalize_pending(self, max_videos: int) -> CommentNormalizeReport:
        """Normalizes up to max_videos FETCHED videos."""
        report = CommentNormalizeReport()
        for video_id, fetched_at in self._comments.list_fetched(max_videos):
            started = self._clock()
            try:
                count = self.normalize(video_id, fetched_at)
            except (OSError, ValueError, KeyError) as error:
                self._collection.record_run(video_id, STAGE, "FAILED", started, self._clock(), repr(error)[:500])
                report.failed += 1
                continue
            self._comments.mark_normalized(video_id, count)
            self._collection.record_run(video_id, STAGE, "OK", started, self._clock())
            report.videos += 1
            report.comments += count
        return report

    def normalize(self, video_id: str, fetched_at: datetime) -> int:
        """Writes the Parquet file of one video and returns its comment count."""
        artifact = self._collection.find_artifact(video_id, ARTIFACT_KIND)
        video = self._collection.get_video(video_id)
        if artifact is None or video is None:
            raise ValueError(f"no raw comments for {video_id}")
        # inlined replies come again in the full reply list, so comments are keyed by ID
        parsed: dict[str, ParsedComment] = {}
        with gzip.open(self._raw_store.resolve(artifact), "rt", encoding="utf-8") as file:
            for line in file:
                for comment in parse_comment_page(json.loads(line)["response"]):
                    parsed.setdefault(comment.comment_id, comment)
        rows = [self._to_row(video_id, video.channel_id, comment, fetched_at) for comment in parsed.values()]
        rows.sort(key=lambda row: (row["posted_at"] or fetched_at, row["comment_id"]))
        if rows:
            with replace_on_success(self.output_path(video_id)) as temporary:
                pq.write_table(pa.Table.from_pylist(rows, schema=COMMENT_SCHEMA), temporary, compression="zstd")
        return len(rows)

    def _to_row(self, video_id: str, channel_id: str, comment: ParsedComment, fetched_at: datetime) -> dict[str, Any]:
        """Builds one Parquet row."""
        features = self._features.extract(comment.text)
        return {
            "comment_id": comment.comment_id,
            "video_id": video_id,
            "parent_id": comment.parent_id,
            "posted_at": comment.posted_at,
            "updated_at": comment.updated_at,
            "fetched_at": fetched_at,
            "author_key": self._pseudonymizer.pseudonymize(comment.author_channel_id),
            "is_owner": comment.author_channel_id == channel_id,
            "text": comment.text,
            "text_norm": features.text_norm,
            "tokens": list(features.tokens),
            "char_len": features.char_len,
            "like_count": comment.like_count,
            "reply_count": comment.reply_count,
        }
