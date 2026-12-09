"""Tests of the chat stage with a fake chat source."""

from __future__ import annotations

import gzip
from datetime import UTC, datetime, timedelta
from pathlib import Path

from GameChatCollector.Domain.Video import CaptureMode, Video, VideoState
from GameChatCollector.Sources.ChatSources import ChatUnavailableError
from GameChatCollector.Stages.ChatCollector import ChatCollector
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)


class FakeChatSource:
    """Writes one line of chat, fails for video IDs starting with 'bad', and raises an unexpected error for 'crash'."""

    def download(self, video_id: str, work_dir: Path) -> Path:
        if video_id.startswith("bad"):
            raise ChatUnavailableError("members only")
        if video_id.startswith("crash"):
            raise PermissionError("file is being used by another process")
        path = work_dir / f"{video_id}.live_chat.json"
        path.write_text('{"replayChatItemAction": {}}\n', encoding="utf-8")
        return path


def add_ended(collection: CollectionRepository, video_id: str, has_replay: bool, hours: int = 2) -> None:
    video = Video(video_id, "UCa", VideoState.ENDED, NOW, actual_start=NOW - timedelta(hours=hours + 3), actual_end=NOW - timedelta(hours=3), final_metadata_at=NOW, is_chat_replay_available=has_replay)
    collection.save_video(video)


def test_chat_is_archived_and_failures_are_given_up_after_the_limit(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    add_ended(collection, "good", True)
    add_ended(collection, "noreplay", False)
    add_ended(collection, "bad1", True, hours=5)
    collector = ChatCollector(collection, FakeChatSource(), RawStore(tmp_path / "Raw"), max_failures=2, clock=lambda: NOW)

    first = collector.collect(max_videos=10)
    assert (first.fetched, first.unavailable, first.failed) == (1, 1, 1)
    good = collection.get_video("good")
    assert good is not None and good.state is VideoState.CHAT_FETCHED and good.capture_mode is CaptureMode.REPLAY
    artifact = collection.find_artifact("good", "chat_replay")
    # the catalog keeps a key relative to the raw root, so Data/ can move
    assert artifact == "Chat/good/REPLAY.jsonl.gz"
    assert gzip.decompress((tmp_path / "Raw" / artifact).read_bytes()).startswith(b'{"replayChatItemAction"')

    second = collector.collect(max_videos=10)
    assert second.unavailable == 1
    bad = collection.get_video("bad1")
    assert bad is not None and bad.state is VideoState.UNAVAILABLE


def test_parallel_downloads_commit_every_video(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for index in range(5):
        add_ended(collection, f"v{index}", True, hours=index + 1)
    collector = ChatCollector(collection, FakeChatSource(), RawStore(tmp_path / "Raw"), clock=lambda: NOW)

    report = collector.collect(max_videos=10, workers=3)

    assert report.fetched == 5
    assert all((v := collection.get_video(f"v{i}")) is not None and v.state is VideoState.CHAT_FETCHED for i in range(5))


def test_stop_request_cancels_downloads_that_have_not_started(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for index in range(6):
        add_ended(collection, f"v{index}", True, hours=index + 1)
    collector = ChatCollector(collection, FakeChatSource(), RawStore(tmp_path / "Raw"), clock=lambda: NOW)

    report = collector.collect(max_videos=10, workers=1, should_stop=lambda: True)

    assert report.fetched < 6


def test_unexpected_error_fails_one_video_and_keeps_the_rest_of_the_batch(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    add_ended(collection, "crash1", True, hours=1)
    for index in range(3):
        add_ended(collection, f"v{index}", True, hours=index + 2)
    collector = ChatCollector(collection, FakeChatSource(), RawStore(tmp_path / "Raw"), clock=lambda: NOW)

    report = collector.collect(max_videos=10, workers=2)

    assert (report.fetched, report.failed) == (3, 1)
    crashed = collection.get_video("crash1")
    assert crashed is not None and crashed.state is VideoState.ENDED
