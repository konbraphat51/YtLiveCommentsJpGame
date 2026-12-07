"""Fluent, immutable query builder over an exported dataset (Docs/SystemDesign.md section 6.4)."""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import yaml

from GameChatCollector.Query.QueryFilters import ChannelFilter, CommentFilter, GameFilter, QueryFilter, SqlFragment, TimeFilter


def flatten_list_columns(table: pa.Table) -> pa.Table:
    """Joins list-of-string columns with spaces, because CSV cannot hold lists."""
    for index, column in enumerate(table.schema):
        if pa.types.is_list(column.type) or pa.types.is_large_list(column.type):
            joined = cast("pa.ChunkedArray[Any]", pc.binary_join(table.column(index).cast(pa.list_(pa.string())), " "))
            table = table.set_column(index, column.name, joined)
    return table


@dataclass(frozen=True)
class DatasetQuery:
    """Each method returns a new query with one more filter; nothing runs until to_arrow, to_polars or write."""

    dataset_dir: Path
    filters: tuple[QueryFilter, ...] = ()
    columns: tuple[str, ...] = ()
    limit: int | None = None
    _connection: duckdb.DuckDBPyConnection | None = field(default=None, compare=False, repr=False)

    @classmethod
    def open(cls, dataset_dir: str | Path) -> DatasetQuery:
        """Opens Dataset.duckdb of an export read-only; view paths resolve relative to the dataset folder."""
        directory = Path(dataset_dir).resolve()
        connection = duckdb.connect(str(directory / "Dataset.duckdb"), read_only=True)
        connection.execute(f"SET file_search_path = '{str(directory).replace(chr(92), '/')}'")
        return cls(directory, _connection=connection)

    def games(self, **settings: Any) -> DatasetQuery:
        """Adds a GameFilter (game_ids, aliases, genres, platforms, release_years, label_types, min_confidence, sources, has_conflict)."""
        return self._with(GameFilter(**_tuples(settings)))

    def comments(self, **settings: Any) -> DatasetQuery:
        """Adds a CommentFilter (types, keywords, tokens, regex, emoji_ids, author_keys, badge flags, amount and length ranges)."""
        return self._with(CommentFilter(**_tuples(settings)))

    def channels(self, **settings: Any) -> DatasetQuery:
        """Adds a ChannelFilter (channel_ids, groups, is_vtuber, subscriber range, tags)."""
        return self._with(ChannelFilter(**_tuples(settings)))

    def time(self, **settings: Any) -> DatasetQuery:
        """Adds a TimeFilter (posted_from, posted_to, segment offset range, stream ratio range)."""
        return self._with(TimeFilter(**settings))

    def select(self, *columns: str) -> DatasetQuery:
        """Restricts the output columns (default: every column of v_messages)."""
        return replace(self, columns=columns)

    def head(self, limit: int) -> DatasetQuery:
        """Limits the number of rows."""
        return replace(self, limit=limit)

    def to_sql(self) -> SqlFragment:
        """Returns the SQL and parameters of the query."""
        parts = [p for f in self.filters for p in f.to_sql()]
        where = " AND ".join(f"({p.sql})" for p in parts)
        sql = f"SELECT {', '.join(self.columns) or '*'} FROM v_messages" + (f" WHERE {where}" if where else "") + (f" LIMIT {int(self.limit)}" if self.limit else "")
        return SqlFragment(sql, tuple(v for p in parts for v in p.params))

    def to_relation(self) -> duckdb.DuckDBPyRelation:
        """Returns a lazy DuckDB relation."""
        query = self.to_sql()
        return self._require_connection().sql(query.sql, params=list(query.params) or None)

    def to_arrow(self) -> pa.Table:
        """Runs the query and returns an Arrow table."""
        table: pa.Table = self.to_relation().to_arrow_table()
        return table

    def to_polars(self) -> Any:
        """Runs the query and returns a polars DataFrame (requires the optional polars package)."""
        polars = importlib.import_module("polars")
        return polars.from_arrow(self.to_arrow())

    def describe(self) -> dict[str, Any]:
        """Returns the dataset version and the resolved filters."""
        manifest_path = self.dataset_dir / "MANIFEST.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
        return {
            "dataset": self.dataset_dir.name,
            "dataset_created_at": manifest.get("created_at"),
            "filters": {type(f).__name__: f.describe() for f in self.filters},
            "columns": list(self.columns),
            "limit": self.limit,
            "run_at": datetime.now(UTC).isoformat(),
        }

    def write(self, path: str | Path) -> Path:
        """Writes the result as Parquet or CSV (by extension) with a sidecar manifest <path>.query.json."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        table = self.to_arrow()
        if target.suffix.lower() == ".csv":
            pacsv.write_csv(flatten_list_columns(table), target)
        else:
            pq.write_table(table, target, compression="zstd")
        target.with_name(target.name + ".query.json").write_text(json.dumps(self.describe() | {"rows": table.num_rows}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return target

    def _with(self, query_filter: QueryFilter) -> DatasetQuery:
        """Returns a copy with one more filter."""
        return replace(self, filters=(*self.filters, query_filter))

    def _require_connection(self) -> duckdb.DuckDBPyConnection:
        """Returns the open connection."""
        if self._connection is None:
            raise RuntimeError("open the query with DatasetQuery.open(path)")
        return self._connection


def _tuples(settings: dict[str, Any]) -> dict[str, Any]:
    """Converts list arguments to tuples so filters stay hashable and immutable."""
    return {k: tuple(v) if isinstance(v, list) else v for k, v in settings.items()}


def load_preset(path: Path, query: DatasetQuery) -> DatasetQuery:
    """Applies a saved filter (Config/Queries/<name>.yaml with keys games, comments, channels, time, columns, limit)."""
    preset = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for axis in ("games", "comments", "channels", "time"):
        if preset.get(axis):
            query = getattr(query, axis)(**preset[axis])
    if preset.get("columns"):
        query = query.select(*preset["columns"])
    if preset.get("limit"):
        query = query.head(int(preset["limit"]))
    return query
