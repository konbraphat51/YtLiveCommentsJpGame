"""SQLite table of the comment stages: one row per video whose post-stream comments were requested."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from GameChatCollector.Domain.Comment import CommentState
from GameChatCollector.Storage.CatalogConnection import open_catalog
from GameChatCollector.Storage.CollectionRepository import ACTIVE_CHANNEL_CONDITION

SCHEMA = """
CREATE TABLE IF NOT EXISTS video_comments (
  video_id TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  requested_at TEXT NOT NULL,
  is_truncated INTEGER NOT NULL DEFAULT 0,
  comment_count INTEGER,
  failures INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS video_comments_state ON video_comments (state);
"""


class CommentRepository:
    """All SQL of the comment stages lives here."""

    def __init__(self, path: Path) -> None:
        """Opens (and creates if needed) the comment table; the videos table must already exist."""
        self._connection = open_catalog(path)
        self._connection.executescript(SCHEMA)

    def close(self) -> None:
        """Closes the connection."""
        self._connection.close()

    def save_result(self, video_id: str, state: CommentState, requested_at: datetime, is_truncated: bool = False) -> None:
        """Stores the outcome of a request (FETCHED, DISABLED or UNAVAILABLE)."""
        with self._connection:
            self._connection.execute(
                """INSERT INTO video_comments (video_id, state, requested_at, is_truncated) VALUES (?, ?, ?, ?)
                ON CONFLICT (video_id) DO UPDATE SET state = excluded.state, requested_at = excluded.requested_at, is_truncated = excluded.is_truncated""",
                (video_id, state.value, requested_at.isoformat(), int(is_truncated)),
            )

    def add_failure(self, video_id: str, requested_at: datetime) -> None:
        """Counts one failed request."""
        with self._connection:
            self._connection.execute(
                """INSERT INTO video_comments (video_id, state, requested_at, failures) VALUES (?, ?, ?, 1)
                ON CONFLICT (video_id) DO UPDATE SET state = excluded.state, requested_at = excluded.requested_at, failures = failures + 1""",
                (video_id, CommentState.FAILED.value, requested_at.isoformat()),
            )

    def mark_normalized(self, video_id: str, comment_count: int) -> None:
        """Moves a video to NORMALIZED and stores its number of comments."""
        with self._connection:
            self._connection.execute("UPDATE video_comments SET state = ?, comment_count = ? WHERE video_id = ?", (CommentState.NORMALIZED.value, comment_count, video_id))

    def list_settled_ids(self, max_failures: int) -> set[str]:
        """Returns the videos that need no further request: every result, and failures that reached the limit."""
        rows = self._connection.execute("SELECT video_id FROM video_comments WHERE state != ? OR failures >= ?", (CommentState.FAILED.value, max_failures))
        return {row["video_id"] for row in rows}

    def list_fetched(self, limit: int) -> list[tuple[str, datetime]]:
        """Returns (video_id, request time) of videos waiting for normalization, leaving out channels that left the cohort."""
        rows = self._connection.execute(
            f"SELECT c.video_id, c.requested_at FROM video_comments c JOIN videos v USING (video_id) WHERE c.state = ? AND v.{ACTIVE_CHANNEL_CONDITION} ORDER BY c.requested_at, c.video_id LIMIT ?",
            (CommentState.FETCHED.value, limit),
        )
        return [(row["video_id"], datetime.fromisoformat(row["requested_at"])) for row in rows]

    def count_by_state(self) -> dict[str, int]:
        """Returns the number of videos per comment state."""
        return {row["state"]: int(row["n"]) for row in self._connection.execute("SELECT state, COUNT(*) AS n FROM video_comments GROUP BY state")}
