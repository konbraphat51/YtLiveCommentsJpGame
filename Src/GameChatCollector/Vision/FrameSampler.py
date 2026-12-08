"""Frame samplers: get still images of a video at given times."""

from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.utils import download_range_func

from GameChatCollector.Storage.AtomicFile import replace_on_success

FRAME_WIDTH = 768
CLIP_SECONDS = 2
MAX_CLIP_HEIGHT = 480


def frame_path(frames_dir: Path, video_id: str, offset_ms: int) -> Path:
    """Returns where the frame of a video at an offset is stored (Frames/{video_id}/{offset_s}.jpg)."""
    return frames_dir / video_id / f"{offset_ms // 1000}.jpg"


class FrameSampler(ABC):
    """Gets frames of a video; implementations differ in how they reach the pixels."""

    @abstractmethod
    def sample(self, video_id: str, offsets_ms: list[int], frames_dir: Path) -> set[int]:
        """Writes the frames to frame_path(...) and returns the offsets that succeeded."""


class FfmpegFrameSampler(FrameSampler):
    """Downloads a 2-second 480p clip with yt-dlp (direct googlevideo URLs return 403 to ffmpeg) and grabs one frame with ffmpeg."""

    def __init__(self, workers: int = 4) -> None:
        """Creates the sampler; workers clips are fetched in parallel."""
        self._workers = workers

    def sample(self, video_id: str, offsets_ms: list[int], frames_dir: Path) -> set[int]:
        """Returns the offsets whose frame was written; members-only or removed videos simply yield none."""
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            outcomes = list(pool.map(lambda offset: self._sample_one(video_id, offset, frames_dir), offsets_ms))
        return {offset for offset, is_ok in zip(offsets_ms, outcomes, strict=True) if is_ok}

    @staticmethod
    def _sample_one(video_id: str, offset_ms: int, frames_dir: Path) -> bool:
        """Fetches one clip, extracts the first frame at 768 px width and deletes the clip."""
        target = frame_path(frames_dir, video_id, offset_ms)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            return True
        start = offset_ms // 1000
        clip_stem = f"{target.stem}.clip"
        options = {
            "format": f"bv*[height<={MAX_CLIP_HEIGHT}]",
            "quiet": True,
            "no_warnings": True,
            "outtmpl": str(target.parent / f"{clip_stem}.%(ext)s"),
            "download_ranges": download_range_func([], [(start, start + CLIP_SECONDS)]),
        }
        try:
            with YoutubeDL(options) as downloader:
                downloader.download([f"https://www.youtube.com/watch?v={video_id}"])
            clips = sorted(target.parent.glob(f"{clip_stem}.*"))
            if clips:
                # a frame interrupted mid-write must not look finished, because an existing frame is never redone
                with replace_on_success(target) as temporary:
                    result = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(clips[0]), "-frames:v", "1", "-vf", f"scale={FRAME_WIDTH}:-2", "-q:v", "4", "-y", str(temporary)], timeout=60, check=False)
                    if result.returncode != 0 or not temporary.exists():
                        raise RuntimeError("ffmpeg wrote no frame")
        except Exception:  # noqa: BLE001 - one unreachable frame must not stop the others
            pass
        for clip in target.parent.glob(f"{clip_stem}.*"):
            clip.unlink(missing_ok=True)
        return target.exists()
