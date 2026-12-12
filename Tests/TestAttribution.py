"""Tests of alias resolution, evidence extraction, segment merging and the attribution stage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from GameChatCollector.Attribution.EvidenceExtractors import ChapterEvidenceExtractor, GameCardEvidenceExtractor, ManualEvidenceExtractor, TitleEvidenceExtractor, extract_title_tokens
from GameChatCollector.Attribution.GameResolver import AliasEntry, GameResolver, normalize_alias
from GameChatCollector.Attribution.GameSegmenter import GameSegmenter
from GameChatCollector.Domain.Attribution import AttributionSource, Game, LabelType
from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository

NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)
MINECRAFT, MARIOKART = "yt:UCminecraft", "yt:UCmariokart"
RESOLVER = GameResolver([Game(MINECRAFT, "マインクラフト", yt_topic_channel_id="UCminecraft"), Game(MARIOKART, "マリオカート8 デラックス")], {}, [AliasEntry("マイクラ", MINECRAFT, "Minecraft"), AliasEntry("マリカ", MARIOKART, "マリオカート8 デラックス")])


def build_video(title: str = "", description: str = "", card: str | None = None, hours: float = 3, video_id: str = "v1") -> Video:
    start = NOW - timedelta(hours=hours + 1)
    return Video(video_id, "UCa", VideoState.NORMALIZED, NOW, title=title, description=description, actual_start=start, actual_end=start + timedelta(hours=hours), game_card_channel_id=card, game_card_title="マインクラフト" if card else None)


def build_segmenter(tmp_path: Path) -> GameSegmenter:
    return GameSegmenter([ManualEvidenceExtractor(tmp_path / "ManualSegments.csv"), ChapterEvidenceExtractor(RESOLVER), GameCardEvidenceExtractor(), TitleEvidenceExtractor(RESOLVER)])


def test_aliases_are_normalized_and_stop_words_never_resolve() -> None:
    assert normalize_alias("【＃マイクラ】 ") == "マイクラ"
    assert normalize_alias("Re:Dive") == "redive"
    match = RESOLVER.resolve("#マイクラ")
    assert match is not None and match.game_id == MINECRAFT
    assert RESOLVER.resolve("マインクラフト") is not None and RESOLVER.resolve("雑談") is None


def test_title_tokens_come_from_brackets_splits_and_hashtags() -> None:
    assert extract_title_tokens("【マイクラ / 雑談】今日も建築 #ホロライブ") == ["マイクラ / 雑談", "マイクラ", "雑談", "ホロライブ"]


def test_chapters_must_start_at_zero_and_increase() -> None:
    assert ChapterEvidenceExtractor.parse_chapters("0:00 開始\n10:00 マリカ\n1:05:30 雑談") == [(0, "開始"), (600000, "マリカ"), (3930000, "雑談")]
    assert ChapterEvidenceExtractor.parse_chapters("5:00 途中から\n10:00 マリカ") == []


def test_chapters_build_game_and_non_game_segments(tmp_path: Path) -> None:
    video = build_video(description="0:00 待機\n0:30:00 マリカ\n2:00:00 マイクラ", card="UCminecraft")
    segments = build_segmenter(tmp_path).segment(video)
    assert [(s.start_ms, s.end_ms, s.label_type, s.game_id) for s in segments] == [
        (0, 1_800_000, LabelType.NON_GAME, None),
        (1_800_000, 7_200_000, LabelType.GAME, MARIOKART),
        (7_200_000, 10_800_000, LabelType.GAME, MINECRAFT),
    ]
    assert {s.source for s in segments} == {AttributionSource.CHAPTER} and not any(s.has_conflict for s in segments)


def test_card_beats_title_and_disagreement_is_flagged(tmp_path: Path) -> None:
    segments = build_segmenter(tmp_path).segment(build_video(title="【マリカ】視聴者参加型", card="UCminecraft"))
    assert len(segments) == 1
    segment = segments[0]
    assert segment.game_id == MINECRAFT and segment.source is AttributionSource.GAME_CARD and segment.has_conflict


def test_title_only_and_no_evidence(tmp_path: Path) -> None:
    title_only = build_segmenter(tmp_path).segment(build_video(title="【マイクラ】建築"))[0]
    assert title_only.source is AttributionSource.TITLE and title_only.game_id == MINECRAFT and title_only.confidence == 0.6
    unknown = build_segmenter(tmp_path).segment(build_video(title="おはよう"))[0]
    assert unknown.label_type is LabelType.UNKNOWN and (unknown.start_ms, unknown.end_ms) == (0, 10_800_000)


def test_manual_segments_win_and_gaps_become_unknown(tmp_path: Path) -> None:
    (tmp_path / "ManualSegments.csv").write_text(f"video_id,start_ms,end_ms,label_type,game_id,note\nv1,600000,1200000,GAME,{MARIOKART},checked\n", encoding="utf-8")
    segments = build_segmenter(tmp_path).segment(build_video(title="【マイクラ】", hours=1))
    assert [(s.start_ms, s.end_ms, s.label_type) for s in segments] == [(0, 600000, LabelType.UNKNOWN), (600000, 1200000, LabelType.GAME), (1200000, 3600000, LabelType.UNKNOWN)]


def test_stage_learns_games_from_cards_and_reports_unresolved_tokens(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    attribution = AttributionRepository(tmp_path / "Catalog.sqlite")
    collection.save_video(build_video(title="【マインクラフト】建築", card="UCminecraft", video_id="a"))
    collection.save_video(build_video(title="【マインクラフト】サバイバル", video_id="b"))
    collection.save_video(build_video(title="【謎のゲーム】初見", video_id="c"))
    (tmp_path / "GameAliases.csv").write_text("alias,game_id,canonical_title\nAPEX,g:apex,Apex Legends\n", encoding="utf-8")

    report = AttributionStage(collection, attribution, tmp_path, clock=lambda: NOW).attribute(is_all=False)

    assert report.videos == 3 and report.labels == {"GAME": 2, "NON_GAME": 0, "UNKNOWN": 1}
    # the title of b resolves through the alias learned from a's game card
    assert attribution.load_segments("b")[0].game_id == MINECRAFT
    assert {g.game_id for g in attribution.list_games()} == {MINECRAFT, "g:apex"}
    assert attribution.list_unresolved_tokens(5) == [("謎のゲーム", 1)]
    video = collection.get_video("c")
    assert video is not None and video.state is VideoState.ATTRIBUTED


def test_stage_can_skip_the_unresolved_token_count(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    attribution = AttributionRepository(tmp_path / "Catalog.sqlite")
    collection.save_video(build_video(title="【謎のゲーム】初見", video_id="c"))

    report = AttributionStage(collection, attribution, tmp_path, clock=lambda: NOW).attribute(is_all=False, is_token_count=False)

    assert report.videos == 1 and attribution.list_unresolved_tokens(5) == []
