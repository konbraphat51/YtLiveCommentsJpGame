"""Stage 9: joins normalized messages with game segments into a versioned star-schema dataset with DuckDB views."""

from __future__ import annotations

import csv
import json
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from GameChatCollector.Attribution.GameSegmenter import RESOLVER_VERSION
from GameChatCollector.Domain.Comment import CommentState
from GameChatCollector.Stages.CommentNormalizer import COMMENT_SCHEMA
from GameChatCollector.Storage.CollectionRepository import ACTIVE_CHANNEL_CONDITION

DIMENSION_QUERIES = {
    "videos": "SELECT video_id, channel_id, title, published_at, actual_start, actual_end, category_id, game_card_channel_id, game_card_title, capture_mode, state FROM videos WHERE state = 'ATTRIBUTED' AND " + ACTIVE_CHANNEL_CONDITION,
    "channels": "SELECT channel_id, title, subscriber_count, policy_version, reference_date, group_name, is_vtuber, tags, is_active FROM channels WHERE is_active = 1",
    "games": "SELECT game_id, canonical_title_ja, canonical_title_en, yt_topic_channel_id, igdb_id, wikidata_qid, genres, platforms, release_year, publisher, is_multiplayer FROM games",
    "game_aliases": "SELECT alias_normalized, game_id, origin FROM game_aliases",
    "game_segments": "SELECT s.* FROM game_segments s JOIN videos v USING (video_id) WHERE v.state = 'ATTRIBUTED' AND v." + ACTIVE_CHANNEL_CONDITION,
    # tells streams without comments from streams whose comments were not collected
    "video_comments": "SELECT c.video_id, c.state, c.requested_at, c.is_truncated, c.comment_count FROM video_comments c JOIN videos v USING (video_id) WHERE v.state = 'ATTRIBUTED' AND v." + ACTIVE_CHANNEL_CONDITION,
    "channel_eligibility": "SELECT channel_id, policy_version, reference_date, evaluated_at, stage, status, failed_criteria, pending_criteria, criteria_json, metrics_json, manual_exclusion_reason FROM channel_eligibility",
}

# non-text columns of the dimension tables; every other column is exported as a string
COLUMN_TYPES: dict[str, pa.DataType] = {
    "category_id": pa.int64(),
    "subscriber_count": pa.int64(),
    "is_vtuber": pa.bool_(),
    "is_active": pa.bool_(),
    "igdb_id": pa.int64(),
    "release_year": pa.int64(),
    "is_multiplayer": pa.bool_(),
    "start_ms": pa.int64(),
    "end_ms": pa.int64(),
    "confidence": pa.float64(),
    "has_conflict": pa.bool_(),
    "is_truncated": pa.bool_(),
    "comment_count": pa.int64(),
}

VIEWS = {
    "v_messages": """
        SELECT m.*, s.game_id AS segment_game_id, g.canonical_title_ja AS game_title_ja, g.canonical_title_en AS game_title_en, g.genres, g.platforms, g.release_year,
               c.title AS channel_title, c.group_name, c.is_vtuber, c.subscriber_count, c.tags AS channel_tags, v.title AS video_title, v.actual_start
        FROM read_parquet('Messages/**/*.parquet', hive_partitioning = true) m
        LEFT JOIN read_parquet('games.parquet') g ON g.game_id = m.game_id
        LEFT JOIN read_parquet('channels.parquet') c ON c.channel_id = m.channel_id
        LEFT JOIN read_parquet('videos.parquet') v ON v.video_id = m.video_id
        LEFT JOIN read_parquet('game_segments.parquet') s ON s.video_id = m.video_id AND s.start_ms = m.segment_start_ms""",
    # comments have no video offset, so they carry every game of the stream instead of one segment
    "v_comments": """
        SELECT m.*, s.game_ids, s.game_titles_ja, c.title AS channel_title, c.group_name, c.is_vtuber, c.subscriber_count, c.tags AS channel_tags, v.title AS video_title, v.actual_start, v.actual_end
        FROM read_parquet('comments.parquet') m
        LEFT JOIN read_parquet('videos.parquet') v ON v.video_id = m.video_id
        LEFT JOIN read_parquet('channels.parquet') c ON c.channel_id = m.channel_id
        LEFT JOIN (
            SELECT video_id, LIST(game_id ORDER BY first_ms) AS game_ids, LIST(title ORDER BY first_ms) AS game_titles_ja
            FROM (
                SELECT s.video_id, s.game_id, ANY_VALUE(g.canonical_title_ja) AS title, MIN(s.start_ms) AS first_ms
                FROM read_parquet('game_segments.parquet') s LEFT JOIN read_parquet('games.parquet') g ON g.game_id = s.game_id
                WHERE s.label_type = 'GAME' GROUP BY s.video_id, s.game_id
            ) GROUP BY video_id
        ) s ON s.video_id = m.video_id""",
    "v_game_segments": """
        SELECT s.*, (s.end_ms - s.start_ms) / 3600000.0 AS hours, v.channel_id, c.title AS channel_title, c.group_name, g.canonical_title_ja AS game_title_ja,
               (SELECT COUNT(*) FROM read_parquet('Messages/**/*.parquet', hive_partitioning = true) m WHERE m.video_id = s.video_id AND m.segment_start_ms = s.start_ms) AS message_count
        FROM read_parquet('game_segments.parquet') s
        JOIN read_parquet('videos.parquet') v USING (video_id)
        LEFT JOIN read_parquet('channels.parquet') c ON c.channel_id = v.channel_id
        LEFT JOIN read_parquet('games.parquet') g ON g.game_id = s.game_id""",
    "v_game_stats": """
        SELECT s.game_id, ANY_VALUE(g.canonical_title_ja) AS game_title_ja, COUNT(DISTINCT s.video_id) AS streams, COUNT(DISTINCT v.channel_id) AS channels,
               SUM(s.end_ms - s.start_ms) / 3600000.0 AS stream_hours,
               (SELECT COUNT(*) FROM read_parquet('Messages/**/*.parquet', hive_partitioning = true) m WHERE m.game_id = s.game_id) AS messages,
               (SELECT COALESCE(SUM(amount_micros), 0) FROM read_parquet('Messages/**/*.parquet', hive_partitioning = true) m WHERE m.game_id = s.game_id AND m.currency = 'JPY') / 1e6 AS super_chat_jpy
        FROM read_parquet('game_segments.parquet') s
        JOIN read_parquet('videos.parquet') v USING (video_id)
        LEFT JOIN read_parquet('games.parquet') g ON g.game_id = s.game_id
        WHERE s.label_type = 'GAME'
        GROUP BY s.game_id""",
    "v_channel_game_matrix": """
        SELECT v.channel_id, s.game_id, SUM(s.end_ms - s.start_ms) / 3600000.0 AS stream_hours,
               (SELECT COUNT(*) FROM read_parquet('Messages/**/*.parquet', hive_partitioning = true) m WHERE m.channel_id = v.channel_id AND m.game_id = s.game_id) AS messages
        FROM read_parquet('game_segments.parquet') s
        JOIN read_parquet('videos.parquet') v USING (video_id)
        WHERE s.label_type = 'GAME'
        GROUP BY v.channel_id, s.game_id""",
}

FACT_QUERY = """
    WITH messages AS (
        -- replay offsets can run slightly past the last segment, so they are clamped into it for the join
        SELECT m.*, LEAST(m.video_offset_ms, e.max_end - 1) AS join_ms
        FROM read_parquet({paths}) m JOIN video_ends e ON e.video_id = m.video_id
    )
    SELECT m.* EXCLUDE (join_ms), s.game_id, s.label_type, s.source AS attribution_source, s.confidence AS attribution_confidence, s.has_conflict,
           s.start_ms AS segment_start_ms, v.channel_id, m.video_offset_ms - s.start_ms AS segment_offset_ms,
           CASE WHEN v.duration_ms > 0 THEN LEAST(1.0, GREATEST(0.0, m.video_offset_ms / v.duration_ms)) END AS stream_offset_ratio,
           strftime(COALESCE(m.posted_at, v.actual_start), '%Y-%m') AS year_month
    FROM messages m
    JOIN segments s ON s.video_id = m.video_id AND m.join_ms >= s.start_ms AND m.join_ms < s.end_ms
    JOIN video_info v ON v.video_id = m.video_id
    WHERE s.label_type IN ({labels})
    ORDER BY s.game_id, v.channel_id, m.video_id, m.video_offset_ms
"""


@dataclass(frozen=True)
class ExportReport:
    """Result of one export."""

    directory: Path
    messages: int
    videos: int
    comments: int


def read_sqlite_table(connection: sqlite3.Connection, query: str) -> pa.Table:
    """Runs a query on the catalog and returns the rows as an Arrow table typed by COLUMN_TYPES."""
    cursor = connection.execute(query)
    columns = [d[0] for d in cursor.description]
    rows = cursor.fetchall()
    schema = pa.schema([pa.field(name, COLUMN_TYPES.get(name, pa.string())) for name in columns])
    data = {name: [_coerce(row[i], schema.field(name).type) for row in rows] for i, name in enumerate(columns)}
    return pa.table(data, schema=schema)


def _coerce(value: Any, data_type: pa.DataType) -> Any:
    """Converts a SQLite value to the Python type Arrow expects for the column."""
    if value is None:
        return None
    if pa.types.is_boolean(data_type):
        return bool(value)
    if pa.types.is_string(data_type):
        return str(value)
    return value


def load_game_attributes(path: Path) -> dict[str, dict[str, Any]]:
    """Reads Config/GameAttributes.csv (curated genres, platforms, release year and so on)."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {row["game_id"]: {k: (v or None) for k, v in row.items() if k != "game_id"} for row in csv.DictReader(file)}


def read_git_commit() -> str | None:
    """Returns the current git commit, or None outside a repository."""
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


class DatasetExporter:
    """Writes Dataset/vYYYYMMDD/: Messages (partitioned by month), comments.parquet, dimension tables, Dataset.duckdb (views only), MANIFEST.json and DATASHEET.md."""

    def __init__(self, catalog_path: Path, normalized_dir: Path, comments_dir: Path, dataset_root: Path, config_dir: Path, clock: Callable[[], datetime] | None = None) -> None:
        """Creates the exporter.

        Args:
            catalog_path: SQLite catalog.
            normalized_dir: Root of the normalized message Parquet files.
            comments_dir: Root of the normalized comment Parquet files.
            dataset_root: Folder that receives vYYYYMMDD directories.
            config_dir: Folder with GameAttributes.csv.
            clock: Optional clock (for tests).
        """
        self._catalog_path = catalog_path
        self._normalized_dir = normalized_dir
        self._comments_dir = comments_dir
        self._dataset_root = dataset_root
        self._config_dir = config_dir
        self._clock = clock or (lambda: datetime.now(UTC))

    def export(self, version: str | None = None, include_unknown: bool = False, alias_hash: str = "", overwrite: bool = False) -> ExportReport:
        """Exports every ATTRIBUTED video of the channels still in the cohort.

        Args:
            version: Directory name (default vYYYYMMDD of today).
            include_unknown: Also export messages in UNKNOWN segments.
            alias_hash: Hash of the alias dictionary used for attribution.
            overwrite: Replace an existing version directory.
        """
        now = self._clock()
        directory = self._dataset_root / (version or f"v{now:%Y%m%d}")
        if directory.exists() and any(directory.iterdir()) and not overwrite:
            raise FileExistsError(f"{directory} exists; pass overwrite to replace it")
        directory.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self._catalog_path) as catalog:
            tables = {name: read_sqlite_table(catalog, query) for name, query in DIMENSION_QUERIES.items()}
        tables["games"] = self._merge_game_attributes(tables["games"])
        for name, table in tables.items():
            pq.write_table(table, directory / f"{name}.parquet", compression="zstd")
        video_ids = [str(v) for v in tables["videos"].column("video_id").to_pylist()]
        paths = [str(self._normalized_dir / f"video_id={v}" / "part-0.parquet").replace("\\", "/") for v in video_ids]
        paths = [p for p in paths if Path(p).exists()]
        messages = self._write_messages(directory, tables, paths, include_unknown)
        comments = self._write_comments(directory, tables)
        self._write_views(directory)
        self._write_manifest(directory, tables, messages, comments, include_unknown, alias_hash, now)
        return ExportReport(directory, messages, len(video_ids), comments)

    def _merge_game_attributes(self, games: pa.Table) -> pa.Table:
        """Fills curated game attributes from Config/GameAttributes.csv."""
        attributes = load_game_attributes(self._config_dir / "GameAttributes.csv")
        rows = games.to_pylist()
        for row in rows:
            for key, value in attributes.get(str(row["game_id"]), {}).items():
                if value is not None and key in row:
                    row[key] = _coerce(int(value) if key in ("release_year", "is_multiplayer") else value, games.schema.field(key).type)
        return pa.Table.from_pylist(rows, schema=games.schema) if rows else games

    def _write_messages(self, directory: Path, tables: dict[str, pa.Table], paths: list[str], include_unknown: bool) -> int:
        """Joins messages to segments and writes Messages/year_month=YYYY-MM/*.parquet; returns the row count."""
        output = directory / "Messages"
        if not paths:
            output.mkdir(exist_ok=True)
            return 0
        labels = ["GAME", "NON_GAME"] + (["UNKNOWN"] if include_unknown else [])
        connection = duckdb.connect()
        connection.register("segments", tables["game_segments"])
        connection.register("videos_arrow", tables["videos"])
        connection.execute("CREATE TEMP TABLE video_info AS SELECT video_id, channel_id, CAST(actual_start AS TIMESTAMPTZ) AS actual_start, " "CAST(epoch_ms(CAST(actual_end AS TIMESTAMPTZ)) - epoch_ms(CAST(actual_start AS TIMESTAMPTZ)) AS DOUBLE) AS duration_ms FROM videos_arrow")
        connection.execute("CREATE TEMP TABLE video_ends AS SELECT video_id, MAX(end_ms) AS max_end FROM segments GROUP BY video_id")
        query = FACT_QUERY.format(paths="[" + ", ".join(f"'{p}'" for p in paths) + "]", labels=", ".join(f"'{label}'" for label in labels))
        target = str(output).replace("\\", "/")
        connection.execute(f"COPY ({query}) TO '{target}' (FORMAT PARQUET, PARTITION_BY (year_month), COMPRESSION ZSTD, OVERWRITE_OR_IGNORE)")
        count = connection.execute(f"SELECT COUNT(*) FROM read_parquet('{target}/**/*.parquet')").fetchone()
        connection.close()
        return int(count[0]) if count else 0

    def _write_comments(self, directory: Path, tables: dict[str, pa.Table]) -> int:
        """Writes comments.parquet, one row per post-stream comment with its channel_id; returns the row count."""
        target = directory / "comments.parquet"
        with_comments = [str(r["video_id"]) for r in tables["video_comments"].to_pylist() if r["state"] == CommentState.NORMALIZED.value and r["comment_count"]]
        if not with_comments:
            pq.write_table(COMMENT_SCHEMA.append(pa.field("channel_id", pa.string())).empty_table(), target, compression="zstd")
            return 0
        paths = [(self._comments_dir / f"video_id={v}" / "part-0.parquet").as_posix() for v in with_comments]
        connection = duckdb.connect()
        connection.register("videos_arrow", tables["videos"])
        source = "[" + ", ".join(f"'{p}'" for p in paths) + "]"
        query = f"SELECT m.*, v.channel_id FROM read_parquet({source}, hive_partitioning = false) m JOIN videos_arrow v ON v.video_id = m.video_id ORDER BY v.channel_id, m.video_id, m.posted_at, m.comment_id"
        connection.execute(f"COPY ({query}) TO '{target.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        connection.close()
        return int(pq.read_metadata(target).num_rows)

    @staticmethod
    def _write_views(directory: Path) -> None:
        """Creates Dataset.duckdb with views over the Parquet files (paths are relative to the dataset folder)."""
        database = directory / "Dataset.duckdb"
        database.unlink(missing_ok=True)
        connection = duckdb.connect(str(database))
        connection.execute(f"SET file_search_path = '{str(directory).replace(chr(92), '/')}'")
        for name in ("videos", "channels", "games", "game_aliases", "game_segments", "video_comments", "channel_eligibility", "comments"):
            connection.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{name}.parquet')")
        connection.execute("CREATE VIEW messages AS SELECT * FROM read_parquet('Messages/**/*.parquet', hive_partitioning = true)")
        for name, sql in VIEWS.items():
            connection.execute(f"CREATE VIEW {name} AS {sql}")
        connection.close()

    @staticmethod
    def _write_manifest(directory: Path, tables: dict[str, pa.Table], messages: int, comments: int, include_unknown: bool, alias_hash: str, now: datetime) -> None:
        """Writes MANIFEST.json and DATASHEET.md."""
        channels = tables["channels"].to_pylist()
        videos = tables["videos"].to_pylist()
        starts = sorted(str(v["actual_start"]) for v in videos if v.get("actual_start"))
        manifest = {
            "created_at": now.isoformat(),
            "code_commit": read_git_commit(),
            "resolver_version": RESOLVER_VERSION,
            "alias_dictionary_hash": alias_hash,
            "policy_versions": sorted({f"{c['policy_version']}@{c['reference_date']}" for c in channels}),
            "cohort_size": sum(1 for c in channels if c.get("is_active")),
            "collection_window": {"first_stream_start": starts[0] if starts else None, "last_stream_start": starts[-1] if starts else None},
            "includes_unknown_segments": include_unknown,
            "row_counts": {name: table.num_rows for name, table in tables.items()} | {"messages": messages, "comments": comments},
            "license": DATA_LICENSE,
        }
        (directory / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (directory / "LICENSE.md").write_text(DATA_LICENSE_TEXT, encoding="utf-8", newline="\n")
        (directory / "DATASHEET.md").write_text(DATASHEET.format(**{k: json.dumps(v, ensure_ascii=False) for k, v in manifest.items()}), encoding="utf-8", newline="\n")


# license of every exported dataset (owner decision, 2026-12-08); the source code is MIT (LICENSE)
DATA_LICENSE = "CC-BY-SA-4.0"
DATA_LICENSE_TEXT = """# Dataset License

This dataset is licensed under the Creative Commons Attribution-ShareAlike 4.0 International License (CC BY-SA 4.0), the license of Wikipedia text: https://creativecommons.org/licenses/by-sa/4.0/

- Attribution: cite the GameChatCollector project (https://github.com/konbraphat51/YtLiveCommentsJpGame) and the dataset version in MANIFEST.json.
- Commenters are pseudonymized (`author_key`, a keyed HMAC); do not try to re-identify them. Broadcasting channels are disclosed by ID and title.
- Chat messages and comments were posted by YouTube users. Their authors keep any rights in their own texts, and use of this data must also follow the YouTube Terms of Service.
- The source code that produced this dataset is MIT-licensed (LICENSE in the repository).
"""

DATASHEET = """# Datasheet

Generated by `collector export`. See `MANIFEST.json` for exact values.

## Composition

- Messages: chat replay of public live streams by the cohort channels, one row per message, joined to the game segment that contains it. Row counts: {row_counts}.
- Comments (`comments.parquet`): comments and replies posted under the archives, one row each, linked to the stream (`video_id`) and, through `v_comments`, to every game of the stream, not to one segment. `video_comments.parquet` tells streams without comments from streams whose comments were not collected.
- Commenters are identified only by `author_key`, a keyed HMAC of their channel ID. Display names and channel IDs are not included.
- Segments labeled `UNKNOWN` are included: {includes_unknown_segments}.

## Collection

- Cohort: channels that passed every inclusion criterion of the channel policy ({policy_versions}; see Docs/ChannelPolicy.md). Cohort size: {cohort_size}.
- Streams: live streams in the Gaming category whose chat replay was available. Window: {collection_window}.
- Game labels: manual > chapter > game card > title (Docs/SystemDesign.md section 5). Resolver {resolver_version}, alias dictionary {alias_dictionary_hash}. Vision-based segmentation is not used in this version.

## Known biases and limits

- Channels are found through a search frame that favors frequent Gaming-category streamers; game streams labeled with other categories are missing.
- Whole-video labels (game card, title) assign every message of a multi-game stream to one game; use `attribution_source` and `attribution_confidence` to filter.
- Comments are a snapshot taken once per stream at `fetched_at`, at a different age for each stream; later comments and likes, and comments deleted before that, are missing. `is_truncated` marks streams with more comments than the limit.
- Messages removed by moderators and members-only streams are absent.

## License and use

- License: {license} (see LICENSE.md). The source code is MIT-licensed.
- Commenters are pseudonymized; broadcasting channels are disclosed. Do not try to re-identify commenters.
- Chat and comment text is user content from public YouTube pages; its authors keep their rights, and use must follow the YouTube Terms of Service.
"""
