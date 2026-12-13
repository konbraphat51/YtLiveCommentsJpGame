"""SQLite tables of the collection pipeline: cohort channels, tracked videos, stage runs and raw artifacts."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from GameChatCollector.Domain.Video import CaptureMode, CohortChannel, Video, VideoState
from GameChatCollector.Storage.CatalogConnection import open_catalog

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
  channel_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  subscriber_count INTEGER,
  policy_version TEXT NOT NULL,
  reference_date TEXT NOT NULL,
  group_name TEXT,
  is_vtuber INTEGER,
  tags TEXT NOT NULL DEFAULT '',
  is_active INTEGER NOT NULL DEFAULT 1,
  added_at TEXT NOT NULL,
  rss_checked_at TEXT,
  backfill_slices INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS videos (
  video_id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL,
  state TEXT NOT NULL,
  discovered_at TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  published_at TEXT,
  scheduled_start TEXT,
  actual_start TEXT,
  actual_end TEXT,
  category_id INTEGER,
  game_card_channel_id TEXT,
  game_card_title TEXT,
  is_chat_replay_available INTEGER,
  capture_mode TEXT,
  metadata_fetched_at TEXT,
  final_metadata_at TEXT,
  skip_reason TEXT,
  discovery_source TEXT NOT NULL DEFAULT 'rss'
);
CREATE INDEX IF NOT EXISTS videos_state ON videos (state);
CREATE TABLE IF NOT EXISTS collection_runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id TEXT,
  stage TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_artifacts (
  path TEXT PRIMARY KEY,
  video_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  fetched_at TEXT NOT NULL
);
"""

# columns added after the first release of a table, applied to older catalogs on open
MIGRATIONS = {
    "channels": {"backfill_slices": "INTEGER NOT NULL DEFAULT 0"},
    "videos": {"discovery_source": "TEXT NOT NULL DEFAULT 'rss'"},
}

# keeps a video unless its channel was deactivated (videos of channels that left the cohort are no longer processed or exported)
ACTIVE_CHANNEL_CONDITION = "channel_id NOT IN (SELECT channel_id FROM channels WHERE is_active = 0)"

VIDEO_COLUMNS = (
    "video_id",
    "channel_id",
    "state",
    "discovered_at",
    "title",
    "description",
    "published_at",
    "scheduled_start",
    "actual_start",
    "actual_end",
    "category_id",
    "game_card_channel_id",
    "game_card_title",
    "is_chat_replay_available",
    "capture_mode",
    "metadata_fetched_at",
    "final_metadata_at",
    "skip_reason",
    "discovery_source",
)


def _format_time(value: datetime | None) -> str | None:
    """Serializes an aware datetime as ISO 8601."""
    return value.isoformat() if value is not None else None


def _parse_time(value: str | None) -> datetime | None:
    """Parses an ISO 8601 string written by _format_time."""
    return datetime.fromisoformat(value) if value else None


class CollectionRepository:
    """All SQL of the collection stages lives here."""

    def __init__(self, path: Path) -> None:
        """Opens (and creates if needed) the catalog tables of the collection stages."""
        self._connection = open_catalog(path)
        self._connection.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Adds columns that older catalogs lack."""
        for table, columns in MIGRATIONS.items():
            existing = {row["name"] for row in self._connection.execute(f"PRAGMA table_info({table})")}
            for column, definition in columns.items():
                if column not in existing:
                    self._connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        self._connection.commit()

    def close(self) -> None:
        """Closes the connection."""
        self._connection.close()

    # --- channels ---

    def upsert_channel(self, channel: CohortChannel, added_at: datetime) -> None:
        """Inserts a cohort channel or refreshes its attributes, keeping added_at and rss_checked_at."""
        with self._connection:
            self._connection.execute(
                """INSERT INTO channels (channel_id, title, subscriber_count, policy_version, reference_date, group_name, is_vtuber, tags, is_active, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (channel_id) DO UPDATE SET title = excluded.title, subscriber_count = excluded.subscriber_count, policy_version = excluded.policy_version,
                reference_date = excluded.reference_date, group_name = excluded.group_name, is_vtuber = excluded.is_vtuber, tags = excluded.tags, is_active = excluded.is_active""",
                (
                    channel.channel_id,
                    channel.title,
                    channel.subscriber_count,
                    channel.policy_version,
                    channel.reference_date,
                    channel.group_name,
                    None if channel.is_vtuber is None else int(channel.is_vtuber),
                    ";".join(channel.tags),
                    int(channel.is_active),
                    added_at.isoformat(),
                ),
            )

    def deactivate_channels_except(self, channel_ids: set[str]) -> int:
        """Marks every channel outside channel_ids inactive; returns how many changed."""
        rows = [row["channel_id"] for row in self._connection.execute("SELECT channel_id FROM channels WHERE is_active = 1")]
        stale = [channel_id for channel_id in rows if channel_id not in channel_ids]
        with self._connection:
            self._connection.executemany("UPDATE channels SET is_active = 0 WHERE channel_id = ?", [(c,) for c in stale])
        return len(stale)

    def list_channels(self, is_active_only: bool = True) -> list[CohortChannel]:
        """Returns cohort channels ordered by channel_id."""
        query = "SELECT * FROM channels" + (" WHERE is_active = 1" if is_active_only else "") + " ORDER BY channel_id"
        return [self._to_channel(row) for row in self._connection.execute(query)]

    def load_rss_checks(self) -> dict[str, datetime | None]:
        """Returns when each active channel's feed was last read."""
        return {row["channel_id"]: _parse_time(row["rss_checked_at"]) for row in self._connection.execute("SELECT channel_id, rss_checked_at FROM channels WHERE is_active = 1")}

    def mark_rss_checked(self, channel_id: str, checked_at: datetime) -> None:
        """Stores when a channel's feed was read."""
        with self._connection:
            self._connection.execute("UPDATE channels SET rss_checked_at = ? WHERE channel_id = ?", (checked_at.isoformat(), channel_id))

    def load_backfill_slices(self) -> dict[str, int]:
        """Returns how many backfill slices each active channel has completed."""
        return {row["channel_id"]: int(row["backfill_slices"]) for row in self._connection.execute("SELECT channel_id, backfill_slices FROM channels WHERE is_active = 1")}

    def mark_backfill_slice_done(self, channel_id: str, slices: int) -> None:
        """Stores the number of completed backfill slices of a channel."""
        with self._connection:
            self._connection.execute("UPDATE channels SET backfill_slices = ? WHERE channel_id = ?", (slices, channel_id))

    def load_collected_game_hours(self, game_category_ids: tuple[int, ...]) -> dict[str, float]:
        """Returns hours of finished game streams tracked per channel (used to balance backfill)."""
        marks = ", ".join("?" * len(game_category_ids))
        rows = self._connection.execute(
            f"SELECT channel_id, SUM((julianday(actual_end) - julianday(actual_start)) * 24) AS hours FROM videos WHERE actual_end IS NOT NULL AND category_id IN ({marks}) GROUP BY channel_id",
            game_category_ids,
        )
        return {row["channel_id"]: float(row["hours"] or 0.0) for row in rows}

    @staticmethod
    def _to_channel(row: sqlite3.Row) -> CohortChannel:
        """Maps a channels row."""
        return CohortChannel(
            channel_id=row["channel_id"],
            title=row["title"],
            subscriber_count=row["subscriber_count"],
            policy_version=row["policy_version"],
            reference_date=row["reference_date"],
            group_name=row["group_name"],
            is_vtuber=None if row["is_vtuber"] is None else bool(row["is_vtuber"]),
            tags=tuple(t for t in row["tags"].split(";") if t),
            is_active=bool(row["is_active"]),
        )

    # --- videos ---

    def add_discovered_videos(self, channel_id: str, video_ids: Iterable[tuple[str, datetime | None]], discovered_at: datetime, source: str = "rss") -> int:
        """Registers (video_id, published_at) pairs as DISCOVERED unless already tracked; returns how many are new.

        Args:
            channel_id: The uploading channel.
            video_ids: Pairs of video ID and publication time.
            discovered_at: When they were found.
            source: "rss" (lane L1 metadata) or "backfill" (lane L2 metadata).
        """
        added = 0
        with self._connection:
            for video_id, published_at in video_ids:
                cursor = self._connection.execute(
                    "INSERT OR IGNORE INTO videos (video_id, channel_id, state, discovered_at, published_at, discovery_source) VALUES (?, ?, ?, ?, ?, ?)",
                    (video_id, channel_id, VideoState.DISCOVERED.value, discovered_at.isoformat(), _format_time(published_at), source),
                )
                added += cursor.rowcount
        return added

    def save_video(self, video: Video) -> None:
        """Writes every field of a tracked video."""
        values = self._to_values(video)
        assignments = ", ".join(f"{column} = excluded.{column}" for column in VIDEO_COLUMNS[1:])
        with self._connection:
            self._connection.execute(
                f"INSERT INTO videos ({', '.join(VIDEO_COLUMNS)}) VALUES ({', '.join('?' * len(VIDEO_COLUMNS))}) ON CONFLICT (video_id) DO UPDATE SET {assignments}",
                values,
            )

    def get_video(self, video_id: str) -> Video | None:
        """Returns one video, or None."""
        row = self._connection.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
        return self._to_video(row) if row else None

    def list_videos(self, states: Iterable[VideoState], limit: int | None = None) -> list[Video]:
        """Returns videos in the given states, oldest discovery first, leaving out videos of channels that left the cohort."""
        names = [s.value for s in states]
        query = f"SELECT * FROM videos WHERE state IN ({', '.join('?' * len(names))}) AND {ACTIVE_CHANNEL_CONDITION} ORDER BY discovered_at, video_id"
        params: list[Any] = list(names)
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        return [self._to_video(row) for row in self._connection.execute(query, params)]

    def list_game_cards(self) -> list[tuple[str, str]]:
        """Returns distinct (game topic channel ID, displayed title) pairs seen on watch pages."""
        rows = self._connection.execute("SELECT game_card_channel_id AS c, MIN(game_card_title) AS t FROM videos WHERE game_card_channel_id IS NOT NULL GROUP BY game_card_channel_id ORDER BY c")
        return [(row["c"], row["t"] or "") for row in rows]

    def count_videos_by_state(self) -> dict[str, int]:
        """Returns the number of videos per state, leaving out videos of channels that left the cohort."""
        return {row["state"]: int(row["n"]) for row in self._connection.execute(f"SELECT state, COUNT(*) AS n FROM videos WHERE {ACTIVE_CHANNEL_CONDITION} GROUP BY state")}

    @staticmethod
    def _to_values(video: Video) -> tuple[Any, ...]:
        """Maps a video to the column order of VIDEO_COLUMNS."""
        return (
            video.video_id,
            video.channel_id,
            video.state.value,
            video.discovered_at.isoformat(),
            video.title,
            video.description,
            _format_time(video.published_at),
            _format_time(video.scheduled_start),
            _format_time(video.actual_start),
            _format_time(video.actual_end),
            video.category_id,
            video.game_card_channel_id,
            video.game_card_title,
            None if video.is_chat_replay_available is None else int(video.is_chat_replay_available),
            video.capture_mode.value if video.capture_mode else None,
            _format_time(video.metadata_fetched_at),
            _format_time(video.final_metadata_at),
            video.skip_reason,
            video.discovery_source,
        )

    @staticmethod
    def _to_video(row: sqlite3.Row) -> Video:
        """Maps a videos row."""
        return Video(
            video_id=row["video_id"],
            channel_id=row["channel_id"],
            state=VideoState(row["state"]),
            discovered_at=datetime.fromisoformat(row["discovered_at"]),
            title=row["title"],
            description=row["description"],
            published_at=_parse_time(row["published_at"]),
            scheduled_start=_parse_time(row["scheduled_start"]),
            actual_start=_parse_time(row["actual_start"]),
            actual_end=_parse_time(row["actual_end"]),
            category_id=row["category_id"],
            game_card_channel_id=row["game_card_channel_id"],
            game_card_title=row["game_card_title"],
            is_chat_replay_available=None if row["is_chat_replay_available"] is None else bool(row["is_chat_replay_available"]),
            capture_mode=CaptureMode(row["capture_mode"]) if row["capture_mode"] else None,
            metadata_fetched_at=_parse_time(row["metadata_fetched_at"]),
            final_metadata_at=_parse_time(row["final_metadata_at"]),
            skip_reason=row["skip_reason"],
            discovery_source=row["discovery_source"],
        )

    # --- runs and artifacts ---

    def record_run(self, video_id: str | None, stage: str, status: str, started_at: datetime, finished_at: datetime, error: str | None = None) -> None:
        """Logs one stage run for a video (status OK, FAILED or SKIPPED)."""
        with self._connection:
            self._connection.execute(
                "INSERT INTO collection_runs (video_id, stage, status, error, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?)",
                (video_id, stage, status, error, started_at.isoformat(), finished_at.isoformat()),
            )

    def count_failures(self, video_id: str, stage: str) -> int:
        """Returns how many times a stage has failed for a video."""
        row = self._connection.execute("SELECT COUNT(*) AS n FROM collection_runs WHERE video_id = ? AND stage = ? AND status = 'FAILED'", (video_id, stage)).fetchone()
        return int(row["n"])

    def list_recent_failures(self, limit: int) -> list[dict[str, Any]]:
        """Returns the latest failed runs."""
        rows = self._connection.execute("SELECT video_id, stage, error, finished_at FROM collection_runs WHERE status = 'FAILED' ORDER BY run_id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    def record_artifact(self, path: str, video_id: str, kind: str, sha256: str, fetched_at: datetime) -> None:
        """Registers a raw file written for a video."""
        with self._connection:
            self._connection.execute("INSERT OR REPLACE INTO raw_artifacts (path, video_id, kind, sha256, fetched_at) VALUES (?, ?, ?, ?, ?)", (path, video_id, kind, sha256, fetched_at.isoformat()))

    def find_artifact(self, video_id: str, kind: str) -> str | None:
        """Returns the latest raw file of a kind for a video, or None."""
        row = self._connection.execute("SELECT path FROM raw_artifacts WHERE video_id = ? AND kind = ? ORDER BY fetched_at DESC LIMIT 1", (video_id, kind)).fetchone()
        return str(row["path"]) if row else None
