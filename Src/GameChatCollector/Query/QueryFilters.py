"""Typed filters, one per axis (game, comment, channel, time); each renders a SQL fragment over the v_messages view."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from GameChatCollector.Attribution.GameResolver import normalize_alias


@dataclass(frozen=True)
class SqlFragment:
    """A WHERE condition with its positional parameters."""

    sql: str
    params: tuple[Any, ...] = ()


def _in(column: str, values: Sequence[Any]) -> SqlFragment:
    """column IN (?, ?, ...)."""
    return SqlFragment(f"{column} IN ({', '.join('?' * len(values))})", tuple(values))


def _any_like(column: str, values: Sequence[str]) -> SqlFragment:
    """(column LIKE ? OR ...) for substring matches in a delimited text column."""
    return SqlFragment("(" + " OR ".join(f"{column} LIKE ?" for _ in values) + ")", tuple(f"%{v}%" for v in values))


class QueryFilter(ABC):
    """One filter axis."""

    @abstractmethod
    def to_sql(self) -> list[SqlFragment]:
        """Returns the conditions this filter adds (combined with AND)."""

    def describe(self) -> dict[str, Any]:
        """Returns the non-empty settings, for the query manifest."""
        return {k: v for k, v in vars(self).items() if v not in (None, ())}


@dataclass(frozen=True)
class GameFilter(QueryFilter):
    """Filters by game identity, attributes and attribution quality; aliases are resolved through game_aliases."""

    game_ids: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    genres: tuple[str, ...] = ()
    platforms: tuple[str, ...] = ()
    release_years: tuple[int, ...] = ()
    label_types: tuple[str, ...] = ()
    min_confidence: float | None = None
    sources: tuple[str, ...] = ()
    has_conflict: bool | None = None

    def to_sql(self) -> list[SqlFragment]:
        """Returns the game conditions."""
        parts: list[SqlFragment] = []
        if self.game_ids or self.aliases:
            # aliases become a game_id set first, so the fact table is filtered on its sorted key
            keys = tuple(normalize_alias(a) for a in self.aliases)
            alias_ids = f"SELECT game_id FROM game_aliases WHERE alias_normalized IN ({', '.join('?' * len(keys))})" if keys else ""
            direct_ids = f"SELECT unnest([{', '.join('?' * len(self.game_ids))}])" if self.game_ids else ""
            parts.append(SqlFragment(f"game_id IN ({' UNION '.join(q for q in (direct_ids, alias_ids) if q)})", (*self.game_ids, *keys)))
        if self.genres:
            parts.append(_any_like("genres", self.genres))
        if self.platforms:
            parts.append(_any_like("platforms", self.platforms))
        if self.release_years:
            parts.append(_in("release_year", self.release_years))
        if self.label_types:
            parts.append(_in("label_type", self.label_types))
        if self.min_confidence is not None:
            parts.append(SqlFragment("attribution_confidence >= ?", (self.min_confidence,)))
        if self.sources:
            parts.append(_in("attribution_source", self.sources))
        if self.has_conflict is not None:
            parts.append(SqlFragment("has_conflict = ?", (int(self.has_conflict),)))
        return parts


@dataclass(frozen=True)
class CommentFilter(QueryFilter):
    """Filters by message type, text, emoji, author and badges."""

    types: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    tokens: tuple[str, ...] = ()
    regex: str | None = None
    emoji_ids: tuple[str, ...] = ()
    author_keys: tuple[str, ...] = ()
    is_member: bool | None = None
    is_moderator: bool | None = None
    is_owner: bool | None = None
    min_amount_micros: int | None = None
    max_amount_micros: int | None = None
    min_chars: int | None = None
    max_chars: int | None = None

    def to_sql(self) -> list[SqlFragment]:
        """Returns the comment conditions; keywords match text_norm as substrings (any of them)."""
        parts: list[SqlFragment] = []
        if self.types:
            parts.append(_in("message_type", self.types))
        if self.keywords:
            parts.append(SqlFragment("(" + " OR ".join("contains(text_norm, ?)" for _ in self.keywords) + ")", tuple(k.lower() for k in self.keywords)))
        if self.tokens:
            parts.append(SqlFragment("list_has_any(tokens, ?)", (list(self.tokens),)))
        if self.regex:
            parts.append(SqlFragment("regexp_matches(text, ?)", (self.regex,)))
        if self.emoji_ids:
            parts.append(SqlFragment("list_has_any(emoji_ids, ?)", (list(self.emoji_ids),)))
        if self.author_keys:
            parts.append(_in("author_key", self.author_keys))
        for column, value in (("is_member", self.is_member), ("is_moderator", self.is_moderator), ("is_owner", self.is_owner)):
            if value is not None:
                parts.append(SqlFragment(f"{column} = ?", (value,)))
        if self.min_amount_micros is not None:
            parts.append(SqlFragment("amount_micros >= ?", (self.min_amount_micros,)))
        if self.max_amount_micros is not None:
            parts.append(SqlFragment("amount_micros <= ?", (self.max_amount_micros,)))
        if self.min_chars is not None:
            parts.append(SqlFragment("char_len >= ?", (self.min_chars,)))
        if self.max_chars is not None:
            parts.append(SqlFragment("char_len <= ?", (self.max_chars,)))
        return parts


@dataclass(frozen=True)
class ChannelFilter(QueryFilter):
    """Filters by channel identity and curated attributes."""

    channel_ids: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    is_vtuber: bool | None = None
    min_subscribers: int | None = None
    max_subscribers: int | None = None
    tags: tuple[str, ...] = ()

    def to_sql(self) -> list[SqlFragment]:
        """Returns the channel conditions."""
        parts: list[SqlFragment] = []
        if self.channel_ids:
            parts.append(_in("channel_id", self.channel_ids))
        if self.groups:
            parts.append(_in("group_name", self.groups))
        if self.is_vtuber is not None:
            parts.append(SqlFragment("is_vtuber = ?", (int(self.is_vtuber),)))
        if self.min_subscribers is not None:
            parts.append(SqlFragment("subscriber_count >= ?", (self.min_subscribers,)))
        if self.max_subscribers is not None:
            parts.append(SqlFragment("subscriber_count <= ?", (self.max_subscribers,)))
        if self.tags:
            parts.append(_any_like("channel_tags", self.tags))
        return parts


@dataclass(frozen=True)
class TimeFilter(QueryFilter):
    """Filters by posting time and by position within the segment or stream."""

    posted_from: datetime | None = None
    posted_to: datetime | None = None
    min_segment_offset_ms: int | None = None
    max_segment_offset_ms: int | None = None
    min_stream_ratio: float | None = None
    max_stream_ratio: float | None = None

    def to_sql(self) -> list[SqlFragment]:
        """Returns the time conditions (posted_to is exclusive)."""
        bounds = [
            ("posted_at >= ?", self.posted_from),
            ("posted_at < ?", self.posted_to),
            ("segment_offset_ms >= ?", self.min_segment_offset_ms),
            ("segment_offset_ms < ?", self.max_segment_offset_ms),
            ("stream_offset_ratio >= ?", self.min_stream_ratio),
            ("stream_offset_ratio <= ?", self.max_stream_ratio),
        ]
        return [SqlFragment(sql, (value,)) for sql, value in bounds if value is not None]
