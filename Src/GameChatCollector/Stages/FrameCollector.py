"""Stage 6: extracts the planned still frames of finished videos and records them (no paid calls)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from GameChatCollector.Domain.Video import Video
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.BinPlanner import plan_frame_offsets
from GameChatCollector.Vision.FrameSampler import FrameSampler
from GameChatCollector.Vision.VideoSelector import VisionVideoSelector

STAGE = "frames"


@dataclass
class FrameReport:
    """Result of one frame collection run."""

    videos: int = 0
    frames: int = 0
    failed: int = 0


class FrameCollector:
    """Samples frames for videos that still lack some of their planned frames."""

    def __init__(self, collection: CollectionRepository, vision: VisionRepository, selector: VisionVideoSelector, sampler: FrameSampler, frames_dir: Path, bin_ms: int, frames_per_bin: int, clock: Callable[[], datetime] | None = None) -> None:
        """Creates the stage; bin_ms and frames_per_bin define the frame plan."""
        self._collection = collection
        self._vision = vision
        self._selector = selector
        self._sampler = sampler
        self._frames_dir = frames_dir
        self._bin_ms = bin_ms
        self._frames_per_bin = frames_per_bin
        self._clock = clock or (lambda: datetime.now(UTC))

    def collect(self, max_videos: int, should_stop: Callable[[], bool] = lambda: False) -> FrameReport:
        """Samples the missing frames of up to max_videos videos; a failed frame is recorded and not retried."""
        report = FrameReport()
        for video in self._selector.list_eligible():
            if report.videos >= max_videos or should_stop():
                break
            missing = self._list_missing_offsets(video)
            if not missing:
                continue
            started = self._clock()
            done = self._sampler.sample(video.video_id, missing, self._frames_dir)
            for offset in missing:
                self._vision.save_frame(video.video_id, offset, offset in done, self._clock())
            report.videos += 1
            report.frames += len(done)
            report.failed += len(missing) - len(done)
            self._collection.record_run(video.video_id, STAGE, "OK" if done else "FAILED", started, self._clock())
        return report

    def _list_missing_offsets(self, video: Video) -> list[int]:
        """Returns the planned offsets of a video that were never attempted."""
        planned = plan_frame_offsets(video.duration_ms or 0, self._bin_ms, self._frames_per_bin)
        attempted = self._vision.list_frame_offsets(video.video_id)
        return [offset for offset in planned if offset not in attempted]
