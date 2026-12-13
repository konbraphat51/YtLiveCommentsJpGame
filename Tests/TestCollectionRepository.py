"""Tests of the collection tables and of cohort activation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from GameChatCollector.Domain.Video import CaptureMode, CohortChannel, Video, VideoState
from GameChatCollector.Selection.CohortActivator import CohortActivator, load_channel_attributes
from GameChatCollector.Storage.CatalogRepository import CatalogRepository, EligibilityRecord
from GameChatCollector.Storage.CollectionRepository import CollectionRepository

NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)


def build_record(channel_id: str, status: str) -> EligibilityRecord:
    return EligibilityRecord(channel_id, "1.0.0", "2026-11-24", NOW.isoformat(), "MEASURED", status, [], [], {}, {}, {"title": f"ch {channel_id}", "subscriber_count": 12000})


def test_video_round_trip_keeps_every_field(tmp_path: Path) -> None:
    repository = CollectionRepository(tmp_path / "Catalog.sqlite")
    assert repository.add_discovered_videos("UCa", [("v1", NOW), ("v2", None)], NOW) == 2
    assert repository.add_discovered_videos("UCa", [("v1", NOW)], NOW) == 0
    video = repository.get_video("v1")
    assert video is not None and video.state is VideoState.DISCOVERED
    video.state = VideoState.ENDED
    video.actual_start, video.actual_end = NOW, NOW + timedelta(hours=2)
    video.capture_mode, video.is_chat_replay_available, video.game_card_title = CaptureMode.REPLAY, True, "マインクラフト"
    repository.save_video(video)
    loaded = repository.get_video("v1")
    assert loaded == video and loaded.duration_ms == 7_200_000
    assert [v.video_id for v in repository.list_videos([VideoState.ENDED])] == ["v1"]
    assert repository.count_videos_by_state() == {"ENDED": 1, "DISCOVERED": 1}


def test_runs_and_artifacts_are_logged(tmp_path: Path) -> None:
    repository = CollectionRepository(tmp_path / "Catalog.sqlite")
    repository.record_run("v1", "chat", "FAILED", NOW, NOW, "boom")
    repository.record_artifact("Raw/Chat/v1/REPLAY.jsonl.gz", "v1", "chat", "abc", NOW)
    assert repository.count_failures("v1", "chat") == 1
    assert repository.list_recent_failures(5)[0]["error"] == "boom"
    assert repository.find_artifact("v1", "chat") == "Raw/Chat/v1/REPLAY.jsonl.gz"


def test_activation_copies_passed_channels_with_curated_attributes(tmp_path: Path) -> None:
    catalog = CatalogRepository(tmp_path / "Catalog.sqlite")
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for channel_id, status in [("UCpass", "PASSED"), ("UCfail", "FAILED"), ("UCold", "PASSED")]:
        catalog.save_eligibility(build_record(channel_id, status))
    attributes_csv = tmp_path / "Channels.csv"
    attributes_csv.write_text("channel_id,group_name,is_vtuber,tags\nUCpass,GroupA,true,fps;collab\n", encoding="utf-8")
    activator = CohortActivator(catalog, collection, load_channel_attributes(attributes_csv))
    assert activator.activate("1.0.0", "2026-11-24", NOW).activated == 2
    channels = {c.channel_id: c for c in collection.list_channels()}
    assert set(channels) == {"UCpass", "UCold"}
    assert channels["UCpass"].group_name == "GroupA" and channels["UCpass"].is_vtuber is True and channels["UCpass"].tags == ("fps", "collab")
    assert channels["UCold"].uploads_playlist_id == "UUold"


def test_videos_of_deactivated_channels_are_not_listed(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for channel_id in ("UCkept", "UCleft"):
        collection.upsert_channel(CohortChannel(channel_id, channel_id, 20000, "1.0.0", "2026-11-24"), NOW)
        collection.save_video(Video(f"v-{channel_id}", channel_id, VideoState.ENDED, NOW))
    collection.save_video(Video("v-unknown", "UCunregistered", VideoState.ENDED, NOW))
    collection.deactivate_channels_except({"UCkept"})
    assert {v.video_id for v in collection.list_videos([VideoState.ENDED])} == {"v-UCkept", "v-unknown"}
    assert collection.count_videos_by_state() == {"ENDED": 2}
