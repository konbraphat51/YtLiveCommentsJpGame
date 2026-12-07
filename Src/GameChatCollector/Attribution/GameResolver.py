"""Normalizes surface strings and resolves them to canonical games through the alias dictionary."""

from __future__ import annotations

import csv
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from GameChatCollector.Domain.Attribution import Game

STRIP_PATTERN = re.compile(r"[\s#＃【】\[\]「」『』〖〗()（）<>《》!！?？。、.,:：~〜～・\-_/|｜]+")
# words that frequently appear in brackets but never name a game
STOP_WORDS = frozenset(
    {
        "",
        "雑談",
        "初見",
        "初見プレイ",
        "参加型",
        "生配信",
        "配信",
        "ライブ",
        "live",
        "ネタバレあり",
        "ネタバレ注意",
        "vtuber",
        "新人vtuber",
        "耐久",
        "コラボ",
        "ゲーム実況",
        "実況",
        "shorts",
        "切り抜き",
        "歌枠",
        "朝活",
        "作業",
        "ゲーム",
        "最終回",
        "後編",
        "前編",
        "女性実況",
        "個人vtuber",
        "vsinger",
        "生放送",
        "pr",
        "the",
        "リメイク",
        "リメイク版",
        # agency names
        "ホロライブ",
        "にじさんじ",
        "ぶいすぽ",
        "ぶいすぽっ",
        "ネオポルテ",
        "ドズル社",
    }
)


def normalize_alias(surface: str) -> str:
    """NFKC, case folding, and removal of #, brackets, punctuation and whitespace."""
    return STRIP_PATTERN.sub("", unicodedata.normalize("NFKC", surface).casefold())


@dataclass(frozen=True)
class AliasEntry:
    """One curated alias row (Config/GameAliases.csv)."""

    alias: str
    game_id: str
    canonical_title: str


def load_alias_file(path: Path) -> list[AliasEntry]:
    """Reads Config/GameAliases.csv (alias, game_id, canonical_title); a missing file means no curated aliases."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as file:
        return [AliasEntry(row["alias"].strip(), row["game_id"].strip(), (row.get("canonical_title") or row["alias"]).strip()) for row in csv.DictReader(file) if row.get("alias") and row.get("game_id")]


@dataclass(frozen=True)
class GameMatch:
    """A resolved surface string."""

    game_id: str
    alias: str


class GameResolver:
    """Exact lookup of normalized aliases; curated aliases win over aliases learned from game cards."""

    def __init__(self, games: list[Game], learned_aliases: dict[str, str], curated: list[AliasEntry]) -> None:
        """Builds the lookup table.

        Args:
            games: Known canonical games.
            learned_aliases: Normalized alias -> game_id learned from game cards.
            curated: Rows of Config/GameAliases.csv.
        """
        self._games = {g.game_id: g for g in games}
        self._aliases: dict[str, str] = dict(learned_aliases)
        for game in games:
            self._aliases.setdefault(normalize_alias(game.canonical_title_ja), game.game_id)
        for entry in curated:
            key = normalize_alias(entry.alias)
            if key and key not in STOP_WORDS:
                self._aliases[key] = entry.game_id
                self._games.setdefault(entry.game_id, Game(entry.game_id, entry.canonical_title))

    @property
    def games(self) -> list[Game]:
        """Every game the resolver knows, including curated ones."""
        return list(self._games.values())

    @property
    def aliases(self) -> dict[str, str]:
        """Normalized alias -> game_id."""
        return dict(self._aliases)

    @property
    def dictionary_hash(self) -> str:
        """Short hash of the alias table, recorded in exports for reproducibility."""
        body = "\n".join(f"{k}\t{v}" for k, v in sorted(self._aliases.items()))
        return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]

    def resolve(self, surface: str) -> GameMatch | None:
        """Returns the game of a surface string, or None (also for stop words)."""
        key = normalize_alias(surface)
        if key in STOP_WORDS:
            return None
        game_id = self._aliases.get(key)
        return GameMatch(game_id, key) if game_id else None
