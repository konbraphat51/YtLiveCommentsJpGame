"""Merges evidence into segments that tile [0, duration) by the priority rules of Docs/SystemDesign.md section 5.2."""

from __future__ import annotations

from GameChatCollector.Attribution.EvidenceExtractors import EvidenceExtractor
from GameChatCollector.Domain.Attribution import AttributionSource, Evidence, GameSegment, LabelType
from GameChatCollector.Domain.Video import Video

# bump when the merge rules or an extractor change in a way that changes labels
RESOLVER_VERSION = "1.1.0"
WHOLE_VIDEO_SOURCES = (AttributionSource.GAME_CARD, AttributionSource.TITLE)


class GameSegmenter:
    """Applies MANUAL > CHAPTER > VISION > GAME_CARD > TITLE; disagreements set has_conflict."""

    def __init__(self, extractors: list[EvidenceExtractor]) -> None:
        """Creates the segmenter with its evidence sources."""
        self._extractors = extractors

    def segment(self, video: Video) -> list[GameSegment]:
        """Returns the segments of a finished video; raises ValueError if its duration is unknown."""
        duration = video.duration_ms
        if duration is None or duration <= 0:
            raise ValueError(f"{video.video_id} has no duration")
        evidence = [e for extractor in self._extractors for e in extractor.extract(video)]
        by_source: dict[AttributionSource, list[Evidence]] = {}
        for item in evidence:
            by_source.setdefault(item.source, []).append(item)
        whole = sorted((e for e in evidence if e.source in WHOLE_VIDEO_SOURCES), key=lambda e: e.source)
        whole_games = {e.game_id for e in whole}
        if AttributionSource.MANUAL in by_source:
            return self._from_ranges(video.video_id, by_source[AttributionSource.MANUAL], duration, conflict_game=None)
        if AttributionSource.CHAPTER in by_source:
            chapter_games = {e.game_id for e in by_source[AttributionSource.CHAPTER] if e.game_id}
            # a card or title naming a game no chapter mentions is flagged for review
            conflict = next((g for g in whole_games if g and g not in chapter_games), None)
            return self._from_ranges(video.video_id, by_source[AttributionSource.CHAPTER], duration, conflict_game=conflict)
        if AttributionSource.VISION in by_source:
            vision_games = {e.game_id for e in by_source[AttributionSource.VISION] if e.game_id}
            # a card or title naming a game the frames never showed is flagged for review
            conflict = next((g for g in whole_games if g and g not in vision_games), None)
            return self._from_ranges(video.video_id, by_source[AttributionSource.VISION], duration, conflict_game=conflict)
        if whole:
            top = whole[0]
            return [GameSegment(video.video_id, 0, duration, LabelType.GAME, top.game_id, top.source, top.source, top.confidence, len(whole_games) > 1, top.evidence, RESOLVER_VERSION)]
        return [GameSegment(video.video_id, 0, duration, LabelType.UNKNOWN, None, None, None, 0.0, False, "", RESOLVER_VERSION)]

    @staticmethod
    def _from_ranges(video_id: str, ranges: list[Evidence], duration: int, conflict_game: str | None) -> list[GameSegment]:
        """Clips ranged evidence to the video, fills gaps with UNKNOWN and merges equal neighbours."""
        segments: list[GameSegment] = []
        cursor = 0
        for item in sorted(ranges, key=lambda e: e.start_ms or 0):
            start, end = max(cursor, item.start_ms or 0), min(duration, item.end_ms if item.end_ms is not None else duration)
            if end <= start:
                continue
            if start > cursor:
                segments.append(GameSegment(video_id, cursor, start, LabelType.UNKNOWN, None, None, None, 0.0, False, "", RESOLVER_VERSION))
            segments.append(GameSegment(video_id, start, end, item.label_type, item.game_id, item.source, item.source if item.game_id else None, item.confidence, conflict_game is not None, item.evidence, RESOLVER_VERSION))
            cursor = end
        if cursor < duration:
            segments.append(GameSegment(video_id, cursor, duration, LabelType.UNKNOWN, None, None, None, 0.0, False, "", RESOLVER_VERSION))
        merged: list[GameSegment] = []
        for segment in segments:
            previous = merged[-1] if merged else None
            if previous and previous.label_type == segment.label_type and previous.game_id == segment.game_id and previous.source == segment.source:
                merged[-1] = GameSegment(video_id, previous.start_ms, segment.end_ms, previous.label_type, previous.game_id, previous.source, previous.identity_source, previous.confidence, previous.has_conflict, previous.evidence, RESOLVER_VERSION)
            else:
                merged.append(segment)
        return merged
