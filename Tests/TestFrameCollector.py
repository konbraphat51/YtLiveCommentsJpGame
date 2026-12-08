"""Tests of the frame stage and the video selector with a fake sampler (no network, no yt-dlp)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Domain.Vision import RunPolicy
from GameChatCollector.Stages.FrameCollector import FrameCollector
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.FrameSampler import FrameSampler, frame_path
from GameChatCollector.Vision.VideoSelector import VisionVideoSelector

NOW = datetime(2026, 12, 9, 3, tzinfo=UTC)
MINUTE = 60_000


class FakeSampler(FrameSampler):
    """Writes empty files; offsets listed in failing are reported as failed."""

    def __init__(self, failing: set[int] | None = None) -> None:
        self.calls: list[tuple[str, list[int]]] = []
        self._failing = failing or set()

    def sample(self, video_id: str, offsets_ms: list[int], frames_dir: Path) -> set[int]:
        self.calls.append((video_id, offsets_ms))
        ok = {o for o in offsets_ms if o not in self._failing}
        for offset in ok:
            path = frame_path(frames_dir, video_id, offset)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"jpeg")
        return ok


def build_video(video_id: str, minutes: int, description: str = "", state: VideoState = VideoState.NORMALIZED) -> Video:
    start = NOW - timedelta(hours=10)
    return Video(video_id, "UCa", state, NOW, title="t", description=description, actual_start=start, actual_end=start + timedelta(minutes=minutes))


def build_collector(tmp_path: Path, sampler: FakeSampler, policy: RunPolicy = RunPolicy.ALWAYS) -> tuple[FrameCollector, CollectionRepository, VisionRepository]:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    vision = VisionRepository(tmp_path / "Catalog.sqlite")
    selector = VisionVideoSelector(collection, policy, lambda v: "0:00" in v.description)
    return FrameCollector(collection, vision, selector, sampler, tmp_path / "Frames", 30 * MINUTE, 3, lambda: NOW), collection, vision


def test_collects_shortest_first_and_never_repeats_frames(tmp_path: Path) -> None:
    sampler = FakeSampler()
    collector, collection, vision = build_collector(tmp_path, sampler)
    collection.save_video(build_video("long", 90))
    collection.save_video(build_video("short", 30))
    collection.save_video(build_video("upcoming", 30, state=VideoState.UPCOMING))
    report = collector.collect(1)
    assert (report.videos, report.frames, report.failed) == (1, 3, 0) and sampler.calls[0][0] == "short"
    assert vision.list_frame_offsets("short", only_ok=True) == {5 * MINUTE, 15 * MINUTE, 25 * MINUTE}
    assert frame_path(tmp_path / "Frames", "short", 5 * MINUTE).read_bytes() == b"jpeg"
    assert collector.collect(5).videos == 1 and [c[0] for c in sampler.calls] == ["short", "long"]
    assert collector.collect(5).videos == 0


def test_failed_frames_are_recorded_and_not_retried(tmp_path: Path) -> None:
    sampler = FakeSampler(failing={15 * MINUTE})
    collector, collection, vision = build_collector(tmp_path, sampler)
    collection.save_video(build_video("v", 30))
    report = collector.collect(5)
    assert (report.frames, report.failed) == (2, 1)
    assert vision.list_frame_offsets("v") == {5 * MINUTE, 15 * MINUTE, 25 * MINUTE} and vision.list_frame_offsets("v", only_ok=True) == {5 * MINUTE, 25 * MINUTE}
    assert collector.collect(5).videos == 0


def test_no_chapters_policy_skips_videos_with_chapters(tmp_path: Path) -> None:
    sampler = FakeSampler()
    collector, collection, _ = build_collector(tmp_path, sampler, RunPolicy.NO_CHAPTERS)
    collection.save_video(build_video("chaptered", 30, description="0:00 start\n10:00 game"))
    collection.save_video(build_video("plain", 30))
    collector.collect(5)
    assert [c[0] for c in sampler.calls] == ["plain"]


def test_frames_stop_at_what_vision_can_afford(tmp_path: Path) -> None:
    sampler = FakeSampler()
    collector, collection, _ = build_collector(tmp_path, sampler)
    collection.save_video(build_video("a", 30))
    collection.save_video(build_video("b", 30))
    # each video needs 3 frames; 4 affordable frames fit only the first video
    report = collector.collect(5, max_frames=4)
    assert report.videos == 1 and report.frames == 3
    assert collector.collect(5, max_frames=0).videos == 0
