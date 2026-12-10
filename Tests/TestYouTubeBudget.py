"""Tests of the shared hourly YouTube budget and of how the chat stage reacts to refusals and to the budget."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Operations.YouTubeBudget import YouTubeBudgetSettings, YouTubeRequestBudget, YouTubeRequestKind
from GameChatCollector.Sources.ChatSources import ChatBlockedError, ChatUnavailableError, is_block_message
from GameChatCollector.Stages.ChatCollector import MAX_CONSECUTIVE_FAILURES, ChatCollector
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

NOW = datetime(2026, 12, 9, 3, tzinfo=UTC)
SETTINGS = YouTubeBudgetSettings(hourly_units=10, costs={YouTubeRequestKind.WATCH_PAGE: 1, YouTubeRequestKind.CHAT_VIDEO: 4, YouTubeRequestKind.FRAME_CLIP: 2})


class FakeClock:
    """Monotonic seconds advanced by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ScriptedChatSource:
    """Refuses (bot check), fails (members only) or succeeds by video ID prefix."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def download(self, video_id: str, work_dir: Path) -> Path:
        self.calls.append(video_id)
        if video_id.startswith("block"):
            raise ChatBlockedError("Sign in to confirm you're not a bot")
        if video_id.startswith("bad"):
            raise ChatUnavailableError("members only")
        path = work_dir / f"{video_id}.live_chat.json"
        path.write_text('{"replayChatItemAction": {}}\n', encoding="utf-8")
        return path


def add_ready(collection: CollectionRepository, video_id: str, hours_ago: int) -> None:
    start = NOW - timedelta(hours=hours_ago)
    collection.save_video(Video(video_id, "UCa", VideoState.ENDED, NOW, actual_start=start, actual_end=start + timedelta(hours=1), final_metadata_at=NOW, is_chat_replay_available=True))


def test_the_budget_refuses_beyond_the_hourly_cap_and_frees_after_an_hour() -> None:
    clock = FakeClock()
    budget = YouTubeRequestBudget(SETTINGS, clock)
    assert budget.try_spend(YouTubeRequestKind.CHAT_VIDEO, 2)
    assert budget.try_spend(YouTubeRequestKind.FRAME_CLIP)
    assert not budget.try_spend(YouTubeRequestKind.WATCH_PAGE)
    assert budget.remaining() == 0
    clock.now = 3600.5
    assert budget.remaining() == 10
    assert YouTubeRequestBudget(None).try_spend(YouTubeRequestKind.CHAT_VIDEO, 10_000)


def test_bot_checks_are_told_apart_from_age_gates() -> None:
    assert is_block_message("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies")
    assert is_block_message("HTTP Error 429: Too Many Requests")
    assert is_block_message("Unable to download video subtitles for 'live_chat': ERROR: [download] Got error: HTTP Error 503: Service Unavailable")
    assert not is_block_message("ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate")


def test_a_refusal_stops_the_batch_and_does_not_count_against_the_video(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    add_ready(collection, "block1", 1)
    for index in range(3):
        add_ready(collection, f"ok{index}", 10 + index)
    source = ScriptedChatSource()
    report = ChatCollector(collection, source, RawStore(tmp_path / "Raw"), clock=lambda: NOW).collect(max_videos=10)
    assert report.is_blocked
    assert collection.count_failures("block1", "chat") == 0
    blocked = collection.get_video("block1")
    assert blocked is not None and blocked.state is VideoState.ENDED


def test_many_failures_in_a_row_brake_the_batch(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for index in range(MAX_CONSECUTIVE_FAILURES + 3):
        add_ready(collection, f"bad{index:02d}", index + 1)
    source = ScriptedChatSource()
    report = ChatCollector(collection, source, RawStore(tmp_path / "Raw"), clock=lambda: NOW).collect(max_videos=50)
    assert report.is_blocked
    assert len(source.calls) == MAX_CONSECUTIVE_FAILURES


def test_the_chat_batch_stops_when_the_budget_runs_out(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for index in range(5):
        add_ready(collection, f"ok{index}", index + 1)
    budget = YouTubeRequestBudget(SETTINGS, FakeClock())
    collector = ChatCollector(collection, ScriptedChatSource(), RawStore(tmp_path / "Raw"), clock=lambda: NOW, youtube_budget=budget)
    report = collector.collect(max_videos=5)
    # 10 units allow two chat downloads of 4 units each
    assert report.fetched == 2 and report.is_throttled
    assert collector.has_ready_work()
