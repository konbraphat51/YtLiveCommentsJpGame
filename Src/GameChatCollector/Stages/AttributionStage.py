"""Stage 8: learns games from game cards, segments normalized videos and records unresolved title tokens (offline, free)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from GameChatCollector.Attribution.EvidenceExtractors import ChapterEvidenceExtractor, EvidenceExtractor, GameCardEvidenceExtractor, ManualEvidenceExtractor, TitleEvidenceExtractor
from GameChatCollector.Attribution.GameResolver import GameResolver, load_alias_file, normalize_alias
from GameChatCollector.Attribution.GameSegmenter import GameSegmenter
from GameChatCollector.Domain.Attribution import Game, LabelType
from GameChatCollector.Domain.Video import VideoState
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository

STAGE = "attribute"


@dataclass
class AttributionReport:
    """Result of one attribution run."""

    games: int = 0
    videos: int = 0
    labels: dict[str, int] | None = None
    dictionary_hash: str = ""


class AttributionStage:
    """Rebuilds the resolver from game cards and Config/GameAliases.csv, then labels videos."""

    def __init__(self, collection: CollectionRepository, attribution: AttributionRepository, config_dir: Path, clock: Callable[[], datetime] | None = None, vision_extractor: EvidenceExtractor | None = None) -> None:
        """Creates the stage.

        Args:
            collection: Collection tables.
            attribution: Attribution tables.
            config_dir: Folder with GameAliases.csv and ManualSegments.csv.
            clock: Optional clock (for tests).
            vision_extractor: Evidence from stored frame judgments; None leaves vision out.
        """
        self._collection = collection
        self._attribution = attribution
        self._config_dir = config_dir
        self._clock = clock or (lambda: datetime.now(UTC))
        self._vision_extractor = vision_extractor

    def learn_games(self) -> GameResolver:
        """Adds a game (and its displayed title as an alias) for every game card seen; returns the resolver."""
        cards = self._collection.list_game_cards()
        self._attribution.upsert_games(Game(f"yt:{channel_id}", title, yt_topic_channel_id=channel_id) for channel_id, title in cards)
        self._attribution.save_learned_aliases({normalize_alias(title): f"yt:{channel_id}" for channel_id, title in cards if normalize_alias(title)}, "game_card")
        curated = load_alias_file(self._config_dir / "GameAliases.csv")
        resolver = GameResolver(self._attribution.list_games(), self._attribution.load_learned_aliases(), curated)
        self._attribution.upsert_games(g for g in resolver.games if not g.game_id.startswith("yt:"))
        self._attribution.replace_curated_aliases({key: game_id for e in curated if (key := normalize_alias(e.alias)) and (game_id := resolver.aliases.get(key))})
        return resolver

    def attribute(self, is_all: bool, max_videos: int | None = None, is_token_count: bool = True) -> AttributionReport:
        """Labels NORMALIZED videos (and already ATTRIBUTED ones when is_all) and moves them to ATTRIBUTED.

        Args:
            is_all: Also re-label ATTRIBUTED videos.
            max_videos: Videos to label (None: all).
            is_token_count: Recount unresolved title tokens over every finished video (slow; alias-curation aid only).
        """
        resolver = self.learn_games()
        extractors: list[EvidenceExtractor] = [ManualEvidenceExtractor(self._config_dir / "ManualSegments.csv"), ChapterEvidenceExtractor(resolver)]
        if self._vision_extractor is not None:
            extractors.append(self._vision_extractor)
        segmenter = GameSegmenter([*extractors, GameCardEvidenceExtractor(), TitleEvidenceExtractor(resolver)])
        states = [VideoState.NORMALIZED, VideoState.ATTRIBUTED] if is_all else [VideoState.NORMALIZED]
        labels: dict[str, int] = {label.value: 0 for label in LabelType}
        report = AttributionReport(games=len(resolver.games), dictionary_hash=resolver.dictionary_hash)
        for video in self._collection.list_videos(states, max_videos):
            started = self._clock()
            segments = segmenter.segment(video)
            self._attribution.save_segments(video.video_id, segments)
            for segment in segments:
                labels[segment.label_type.value] += 1
            video.state = VideoState.ATTRIBUTED
            self._collection.save_video(video)
            self._collection.record_run(video.video_id, STAGE, "OK", started, self._clock())
            report.videos += 1
        if is_token_count:
            self._attribution.replace_unresolved_tokens(self._count_unresolved(resolver))
        report.labels = labels
        return report

    def _count_unresolved(self, resolver: GameResolver) -> Counter[str]:
        """Counts title tokens that resolve to no game, over every finished game stream (input for alias curation)."""
        extractor = TitleEvidenceExtractor(resolver)
        for video in self._collection.list_videos([VideoState.ENDED, VideoState.CHAT_FETCHED, VideoState.NORMALIZED, VideoState.ATTRIBUTED, VideoState.UNAVAILABLE]):
            extractor.extract(video)
        return extractor.unresolved
