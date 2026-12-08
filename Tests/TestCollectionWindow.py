"""Tests of the collection window: Japan-date bounds, membership and newest-first order."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Operations.CollectionWindow import CollectionWindow, CollectionWindowSettings, ProcessingOrder


def make_video(video_id: str, published: datetime | None, actual_start: datetime | None = None) -> Video:
    return Video(video_id, "UCx", VideoState.ENDED, datetime(2026, 12, 8, tzinfo=UTC), published_at=published, actual_start=actual_start)


def test_inclusive_japan_dates_become_a_half_open_range() -> None:
    window = CollectionWindow.from_settings(CollectionWindowSettings(start_date=date(2025, 12, 1), end_date=date(2026, 12, 1)))
    # 2025-12-01 00:00 JST is 2025-11-30 15:00 UTC; the end day 2026-12-01 is included up to 23:59 JST
    assert window.contains(datetime(2025, 11, 30, 15, tzinfo=UTC))
    assert not window.contains(datetime(2025, 11, 30, 14, 59, tzinfo=UTC))
    assert window.contains(datetime(2026, 12, 1, 14, 59, tzinfo=UTC))
    assert not window.contains(datetime(2026, 12, 1, 15, tzinfo=UTC))
    assert window.contains(None)


def test_select_keeps_videos_inside_newest_broadcast_first() -> None:
    window = CollectionWindow(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))
    videos = [
        make_video("old", datetime(2026, 2, 1, tzinfo=UTC)),
        make_video("outside", datetime(2026, 12, 5, tzinfo=UTC)),
        # the actual start wins over the publication time (a waiting room created early)
        make_video("started", datetime(2025, 12, 20, tzinfo=UTC), actual_start=datetime(2026, 6, 1, tzinfo=UTC)),
        make_video("new", datetime(2026, 11, 30, tzinfo=UTC)),
    ]
    assert [v.video_id for v in window.select(videos)] == ["new", "started", "old"]


def test_a_missing_file_means_unbounded(tmp_path: Path) -> None:
    window = CollectionWindow.load(tmp_path / "Missing.yaml")
    assert window.start is None and window.end is None


def test_new_uploads_are_accepted_only_until_the_window_ends() -> None:
    window = CollectionWindow(None, datetime(2026, 12, 1, tzinfo=UTC))
    assert window.accepts_new_uploads(datetime(2026, 11, 30, tzinfo=UTC))
    assert not window.accepts_new_uploads(datetime(2026, 12, 9, tzinfo=UTC))
    assert CollectionWindow.unbounded().accepts_new_uploads(datetime(2030, 1, 1, tzinfo=UTC))


def test_random_order_is_a_stable_permutation_of_the_window() -> None:
    window = CollectionWindow(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC), ProcessingOrder.RANDOM, "s")
    videos = [make_video(f"v{i:02d}", datetime(2026, 1 + i % 11, 1, tzinfo=UTC)) for i in range(30)]
    first = [v.video_id for v in window.select(videos)]
    assert first == [v.video_id for v in window.select(list(reversed(videos)))]
    assert first != [v.video_id for v in CollectionWindow(window.start, window.end).select(videos)]
    assert sorted(first) == sorted(v.video_id for v in videos)
    assert window.needs_whole_window_discovery
