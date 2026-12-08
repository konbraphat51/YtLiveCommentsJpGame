"""Tests that stored vision judgments enter attribution with the right priority and without any API access."""

from __future__ import annotations

from pathlib import Path

from GameChatCollector.Attribution.EvidenceExtractors import ChapterEvidenceExtractor, GameCardEvidenceExtractor, ManualEvidenceExtractor, TitleEvidenceExtractor, VisionEvidenceExtractor
from GameChatCollector.Attribution.GameSegmenter import GameSegmenter
from GameChatCollector.Domain.Attribution import AttributionSource, LabelType
from GameChatCollector.Domain.Vision import FrameJudgment
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.BinAggregator import BinAggregator
from GameChatCollector.Vision.VisionPrompt import PROMPT_VERSION
from TestAttribution import MARIOKART, MINECRAFT, NOW, RESOLVER, build_video

MODEL = "gpt-5.4-mini"
MINUTE = 60_000


def store_judgments(repository: VisionRepository, video_id: str, answers: list[tuple[int, str]]) -> None:
    repository.save_judgments([FrameJudgment(video_id, minute * MINUTE, MODEL, PROMPT_VERSION, game_id, "gameplay", 0.9, 750, 20, 0.0, True) for minute, game_id in answers])


def build_segmenter(tmp_path: Path, repository: VisionRepository) -> GameSegmenter:
    vision = VisionEvidenceExtractor(repository, BinAggregator(30 * MINUTE), MODEL, PROMPT_VERSION)
    return GameSegmenter([ManualEvidenceExtractor(tmp_path / "ManualSegments.csv"), ChapterEvidenceExtractor(RESOLVER), vision, GameCardEvidenceExtractor(), TitleEvidenceExtractor(RESOLVER)])


# two 1-hour games: Mario Kart first, then a Minecraft hour that is mostly a talk screen in the middle bin
SWITCH = [(5, MARIOKART), (15, MARIOKART), (25, MARIOKART), (35, MINECRAFT), (45, MINECRAFT), (55, MINECRAFT)]


def test_vision_beats_card_and_title_and_flags_the_disagreement(tmp_path: Path) -> None:
    repository = VisionRepository(tmp_path / "Catalog.sqlite")
    store_judgments(repository, "v1", SWITCH)
    segments = build_segmenter(tmp_path, repository).segment(build_video(title="【マイクラ】", card="UCminecraft", hours=1))
    assert [(s.start_ms, s.end_ms, s.game_id, s.source) for s in segments] == [(0, 30 * MINUTE, MARIOKART, AttributionSource.VISION), (30 * MINUTE, 60 * MINUTE, MINECRAFT, AttributionSource.VISION)]
    assert not any(s.has_conflict for s in segments)
    only_mario = build_segmenter(tmp_path, repository).segment(build_video(title="", card="UCminecraft", hours=0.5))
    assert only_mario[0].game_id == MARIOKART and only_mario[0].has_conflict


def test_chapters_and_manual_beat_vision(tmp_path: Path) -> None:
    repository = VisionRepository(tmp_path / "Catalog.sqlite")
    store_judgments(repository, "v1", SWITCH)
    chaptered = build_video(description="0:00 マイクラ\n0:30:00 マリカ", hours=1)
    assert {s.source for s in build_segmenter(tmp_path, repository).segment(chaptered)} == {AttributionSource.CHAPTER}
    (tmp_path / "ManualSegments.csv").write_text(f"video_id,start_ms,end_ms,label_type,game_id,note\nv1,0,3600000,GAME,{MARIOKART},checked\n", encoding="utf-8")
    assert {s.source for s in build_segmenter(tmp_path, repository).segment(chaptered)} == {AttributionSource.MANUAL}


def test_no_judgments_falls_back_to_card_and_unknown_bins_are_gaps(tmp_path: Path) -> None:
    repository = VisionRepository(tmp_path / "Catalog.sqlite")
    segmenter = build_segmenter(tmp_path, repository)
    assert segmenter.segment(build_video(card="UCminecraft", hours=1))[0].source is AttributionSource.GAME_CARD
    store_judgments(repository, "v1", [(5, MARIOKART), (15, MINECRAFT), (25, "NON_GAME"), (35, "NON_GAME"), (45, "NON_GAME"), (55, MARIOKART)])
    segments = segmenter.segment(build_video(hours=1))
    assert [(s.label_type, s.source) for s in segments] == [(LabelType.UNKNOWN, None), (LabelType.NON_GAME, AttributionSource.VISION)]


def test_stage_reattributes_from_stored_judgments_only(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    attribution = AttributionRepository(tmp_path / "Catalog.sqlite")
    vision = VisionRepository(tmp_path / "Catalog.sqlite")
    collection.save_video(build_video(title="【マイクラ】", card="UCminecraft", hours=1))
    store_judgments(vision, "v1", SWITCH)
    extractor = VisionEvidenceExtractor(vision, BinAggregator(30 * MINUTE), MODEL, PROMPT_VERSION)
    AttributionStage(collection, attribution, tmp_path, clock=lambda: NOW, vision_extractor=extractor).attribute(is_all=False)
    segments = attribution.load_segments("v1")
    assert [s.source for s in segments] == [AttributionSource.VISION] * 2 and segments[0].resolver_version == "1.1.0"
