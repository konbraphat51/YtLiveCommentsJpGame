"""SQLite tables of game attribution: games, learned aliases, segments and the unresolved-token report."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from GameChatCollector.Annotation.AnnotationRecords import SegmentRecord
from GameChatCollector.Domain.Attribution import AttributionSource, Game, GameSegment, LabelType

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  game_id TEXT PRIMARY KEY,
  canonical_title_ja TEXT NOT NULL,
  canonical_title_en TEXT,
  yt_topic_channel_id TEXT,
  igdb_id INTEGER,
  wikidata_qid TEXT,
  genres TEXT,
  platforms TEXT,
  release_year INTEGER,
  publisher TEXT,
  is_multiplayer INTEGER
);
CREATE TABLE IF NOT EXISTS game_aliases (
  alias_normalized TEXT PRIMARY KEY,
  game_id TEXT NOT NULL,
  origin TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS game_segments (
  video_id TEXT NOT NULL,
  start_ms INTEGER NOT NULL,
  end_ms INTEGER NOT NULL,
  game_id TEXT,
  label_type TEXT NOT NULL,
  source TEXT,
  identity_source TEXT,
  confidence REAL NOT NULL,
  has_conflict INTEGER NOT NULL,
  evidence TEXT NOT NULL,
  resolver_version TEXT NOT NULL,
  PRIMARY KEY (video_id, start_ms)
);
CREATE TABLE IF NOT EXISTS unresolved_tokens (
  token TEXT PRIMARY KEY,
  count INTEGER NOT NULL
);
"""


class AttributionRepository:
    """All SQL of the attribution stage lives here."""

    def __init__(self, path: Path) -> None:
        """Opens (and creates if needed) the attribution tables."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(SCHEMA)

    def close(self) -> None:
        """Closes the connection."""
        self._connection.close()

    def upsert_games(self, games: Iterable[Game]) -> None:
        """Inserts games or refreshes their titles and topic channel."""
        with self._connection:
            self._connection.executemany(
                """INSERT INTO games (game_id, canonical_title_ja, canonical_title_en, yt_topic_channel_id) VALUES (?, ?, ?, ?)
                ON CONFLICT (game_id) DO UPDATE SET canonical_title_ja = excluded.canonical_title_ja,
                canonical_title_en = COALESCE(excluded.canonical_title_en, games.canonical_title_en), yt_topic_channel_id = COALESCE(excluded.yt_topic_channel_id, games.yt_topic_channel_id)""",
                [(g.game_id, g.canonical_title_ja, g.canonical_title_en, g.yt_topic_channel_id) for g in games],
            )

    def list_games(self) -> list[Game]:
        """Returns every stored game."""
        rows = self._connection.execute("SELECT game_id, canonical_title_ja, canonical_title_en, yt_topic_channel_id FROM games ORDER BY game_id")
        return [Game(row["game_id"], row["canonical_title_ja"], row["canonical_title_en"], row["yt_topic_channel_id"]) for row in rows]

    def save_learned_aliases(self, aliases: dict[str, str], origin: str) -> None:
        """Stores normalized alias -> game_id pairs; an existing alias keeps its first game."""
        with self._connection:
            self._connection.executemany("INSERT OR IGNORE INTO game_aliases (alias_normalized, game_id, origin) VALUES (?, ?, ?)", [(a, g, origin) for a, g in aliases.items()])

    def replace_curated_aliases(self, aliases: dict[str, str]) -> None:
        """Replaces the aliases that came from Config/GameAliases.csv; they override learned ones."""
        with self._connection:
            self._connection.execute("DELETE FROM game_aliases WHERE origin = 'curated'")
            self._connection.executemany("INSERT OR REPLACE INTO game_aliases (alias_normalized, game_id, origin) VALUES (?, ?, 'curated')", list(aliases.items()))

    def load_learned_aliases(self) -> dict[str, str]:
        """Returns the aliases learned from game cards."""
        return {row["alias_normalized"]: row["game_id"] for row in self._connection.execute("SELECT alias_normalized, game_id FROM game_aliases WHERE origin != 'curated'")}

    def save_segments(self, video_id: str, segments: list[GameSegment]) -> None:
        """Replaces the segments of a video."""
        with self._connection:
            self._connection.execute("DELETE FROM game_segments WHERE video_id = ?", (video_id,))
            self._connection.executemany(
                "INSERT INTO game_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        s.video_id,
                        s.start_ms,
                        s.end_ms,
                        s.game_id,
                        s.label_type.value,
                        s.source.name if s.source else None,
                        s.identity_source.name if s.identity_source else None,
                        s.confidence,
                        int(s.has_conflict),
                        s.evidence,
                        s.resolver_version,
                    )
                    for s in segments
                ],
            )

    def load_segments(self, video_id: str) -> list[GameSegment]:
        """Returns the segments of a video in time order."""
        rows = self._connection.execute("SELECT * FROM game_segments WHERE video_id = ? ORDER BY start_ms", (video_id,))
        return [
            GameSegment(
                row["video_id"],
                row["start_ms"],
                row["end_ms"],
                LabelType(row["label_type"]),
                row["game_id"],
                AttributionSource[row["source"]] if row["source"] else None,
                AttributionSource[row["identity_source"]] if row["identity_source"] else None,
                row["confidence"],
                bool(row["has_conflict"]),
                row["evidence"],
                row["resolver_version"],
            )
            for row in rows
        ]

    def replace_unresolved_tokens(self, counts: Counter[str]) -> None:
        """Replaces the unresolved-token report."""
        with self._connection:
            self._connection.execute("DELETE FROM unresolved_tokens")
            self._connection.executemany("INSERT INTO unresolved_tokens (token, count) VALUES (?, ?)", list(counts.items()))

    def list_unresolved_tokens(self, limit: int) -> list[tuple[str, int]]:
        """Returns the most frequent unresolved title tokens."""
        rows = self._connection.execute("SELECT token, count FROM unresolved_tokens ORDER BY count DESC, token LIMIT ?", (limit,))
        return [(row["token"], int(row["count"])) for row in rows]

    def list_segment_records(self, is_normalized_only: bool = False) -> list[SegmentRecord]:
        """Returns every segment joined with its video, channel and game titles, optionally only for videos with normalized chat."""
        condition = "WHERE v.state IN ('NORMALIZED', 'ATTRIBUTED')" if is_normalized_only else ""
        rows = self._connection.execute(f"""SELECT s.video_id, s.start_ms, s.end_ms, s.game_id, s.label_type, s.source, g.canonical_title_ja AS game_title,
            COALESCE(v.title, '') AS video_title, COALESCE(c.title, '') AS channel_title
            FROM game_segments s JOIN videos v ON v.video_id = s.video_id LEFT JOIN channels c ON c.channel_id = v.channel_id
            LEFT JOIN games g ON g.game_id = s.game_id {condition} ORDER BY s.video_id, s.start_ms""")
        return [SegmentRecord(row["video_id"], row["start_ms"], row["end_ms"], LabelType(row["label_type"]), row["game_id"], row["game_title"] or "", row["source"], row["video_title"], row["channel_title"]) for row in rows]
