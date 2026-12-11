"""Stage 4: downloads the chat replay of finished game streams into the raw store."""

from __future__ import annotations

import logging
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from GameChatCollector.Domain.Video import CaptureMode, Video, VideoState
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Operations.YouTubeBudget import YouTubeRequestBudget, YouTubeRequestKind
from GameChatCollector.Sources.ChatSources import ChatBlockedError, ChatSource, ChatUnavailableError
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

STAGE = "chat"
ARTIFACT_KIND = "chat_replay"
# Prefix of the scratch folders in the system temp directory (StartupCleaner removes stale ones)
SCRATCH_PREFIX = "chat_"
# Folder under Data/ for staging downloads, so they stay off the system drive
SCRATCH_DIR_NAME = "Scratch"
# Consecutive failed downloads after which a batch stops, as they more likely mean a refusal than bad videos
MAX_CONSECUTIVE_FAILURES = 5
BLOCKED_STATUS = "BLOCKED"

_logger = logging.getLogger(__name__)


@dataclass
class ChatReport:
    """Result of one chat run."""

    fetched: int = 0
    unavailable: int = 0
    failed: int = 0
    # YouTube refused us, or too many downloads failed in a row; the daemon backs the stage off
    is_blocked: bool = False
    # the hourly YouTube budget ran out before the batch was done
    is_throttled: bool = False

    def add(self, other: ChatReport) -> None:
        """Adds the counts and flags of a later run in the same stage."""
        self.fetched += other.fetched
        self.unavailable += other.unavailable
        self.failed += other.failed
        self.is_blocked = self.is_blocked or other.is_blocked
        self.is_throttled = self.is_throttled or other.is_throttled


@dataclass(frozen=True)
class _Download:
    """Outcome of one worker-thread download."""

    started: datetime
    path: Path | None = None
    digest: str = ""
    error: str | None = None
    is_blocked: bool = False
    # not started because the batch was halted
    is_skipped: bool = False


class _BatchBrake:
    """Halts a batch, across worker threads, on a refusal, on too many failures in a row or on a stop request."""

    def __init__(self, should_stop: Callable[[], bool] | None) -> None:
        """Creates an open brake."""
        self._should_stop = should_stop
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self.is_blocked = False

    def is_halted(self) -> bool:
        """Tells whether downloads that have not started should be skipped."""
        with self._lock:
            return self.is_blocked or (self._should_stop is not None and self._should_stop())

    def record(self, result: _Download) -> None:
        """Updates the brake with a finished download."""
        with self._lock:
            self._consecutive_failures = self._consecutive_failures + 1 if result.error is not None else 0
            if result.is_blocked or self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                self.is_blocked = True


class ChatCollector:
    """Fetches the replay of ENDED videos whose metadata is final; a video with no replay becomes UNAVAILABLE."""

    def __init__(self, collection: CollectionRepository, source: ChatSource, raw_store: RawStore, max_failures: int = 3, clock: Callable[[], datetime] | None = None, window: CollectionWindow | None = None, youtube_budget: YouTubeRequestBudget | None = None, scratch_dir: Path | None = None) -> None:
        """Creates the collector.

        Args:
            collection: Collection tables.
            source: Chat downloader.
            raw_store: Where raw chat is archived.
            max_failures: Failed attempts after which a video is given up as UNAVAILABLE.
            clock: Optional clock (for tests).
            window: Broadcast period; videos outside it are not fetched, the rest go newest first.
            youtube_budget: Hourly cap on YouTube work shared with the other stages (default: unlimited).
            scratch_dir: Where downloads are staged (default: the system temp folder, usually on C:).
        """
        self._scratch_dir = scratch_dir
        self._collection = collection
        self._source = source
        self._raw_store = raw_store
        self._max_failures = max_failures
        self._clock = clock or (lambda: datetime.now(UTC))
        self._window = window or CollectionWindow.unbounded()
        self._youtube_budget = youtube_budget or YouTubeRequestBudget(None)

    def list_ready(self) -> list[Video]:
        """Returns ENDED videos in the window whose final metadata (game card, replay flag) has been read, newest broadcast first."""
        return [v for v in self._window.select(self._collection.list_videos([VideoState.ENDED])) if v.final_metadata_at is not None]

    def collect(self, max_videos: int, workers: int = 1, should_stop: Callable[[], bool] | None = None) -> ChatReport:
        """Fetches the chat of up to max_videos ready videos.

        Downloads run in worker threads; every catalog write stays on the calling thread (SQLite connections are not shared).

        Args:
            max_videos: Videos to process.
            workers: Parallel downloads.
            should_stop: Polled between videos; when true, downloads that have not started are cancelled.
        """
        report = ChatReport()
        pending: list[Video] = []
        for video in self.list_ready()[:max_videos]:
            if not video.is_chat_replay_available:
                self._give_up(video, "chat replay is not available", self._clock())
                report.unavailable += 1
            elif self._youtube_budget.try_spend(YouTubeRequestKind.CHAT_VIDEO):
                pending.append(video)
            else:
                report.is_throttled = True
                break
        brake = _BatchBrake(should_stop)
        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = {executor.submit(self._download_unless_halted, video, brake): video for video in pending}
            for future in as_completed(futures):
                result = future.result()
                if not result.is_skipped:
                    self._commit(futures[future], result, report)
        report.is_blocked = brake.is_blocked
        return report

    def has_ready_work(self) -> bool:
        """Tells whether ready videos are still waiting (the daemon then skips its idle sleep)."""
        return bool(self.list_ready())

    def _download_unless_halted(self, video: Video, brake: _BatchBrake) -> _Download:
        """Runs in a worker thread: downloads one video unless the batch was halted, then feeds the brake."""
        if brake.is_halted():
            return _Download(self._clock(), is_skipped=True)
        try:
            result = self._download(video)
        except Exception as error:  # noqa: BLE001 - one broken download must not discard the rest of the batch
            _logger.exception("chat: download of %s failed unexpectedly", video.video_id)
            result = _Download(self._clock(), error=f"{type(error).__name__}: {error}"[:500])
        brake.record(result)
        return result

    def _download(self, video: Video) -> _Download:
        """Downloads and archives one video's chat; touches no catalog state, so it is safe in a worker thread."""
        started = self._clock()
        # yt-dlp can leave a file open after a failed download; StartupCleaner removes such leftovers later
        if self._scratch_dir is not None:
            self._scratch_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=SCRATCH_PREFIX, dir=self._scratch_dir, ignore_cleanup_errors=True) as scratch:
            try:
                downloaded = self._source.download(video.video_id, Path(scratch))
                path, digest = self._raw_store.put_file(f"Chat/{video.video_id}/{CaptureMode.REPLAY.value}.jsonl", downloaded)
            except ChatBlockedError as error:
                return _Download(started, error=str(error)[:500], is_blocked=True)
            except ChatUnavailableError as error:
                return _Download(started, error=str(error)[:500])
        return _Download(started, path=path, digest=digest)

    def _commit(self, video: Video, result: _Download, report: ChatReport) -> None:
        """Records a download result and moves the video to CHAT_FETCHED, or counts the failure."""
        if result.is_blocked:
            # a refusal says nothing about the video, so it does not count towards giving the video up
            self._collection.record_run(video.video_id, STAGE, BLOCKED_STATUS, result.started, self._clock(), result.error)
            return
        if result.error is not None or result.path is None:
            self._collection.record_run(video.video_id, STAGE, "FAILED", result.started, self._clock(), result.error)
            if self._collection.count_failures(video.video_id, STAGE) >= self._max_failures:
                self._give_up(video, f"chat download failed {self._max_failures} times", result.started)
                report.unavailable += 1
            else:
                report.failed += 1
            return
        finished = self._clock()
        self._collection.record_artifact(self._raw_store.to_key(result.path), video.video_id, ARTIFACT_KIND, result.digest, finished)
        video.state, video.capture_mode = VideoState.CHAT_FETCHED, CaptureMode.REPLAY
        self._collection.save_video(video)
        self._collection.record_run(video.video_id, STAGE, "OK", result.started, finished)
        report.fetched += 1

    def _give_up(self, video: Video, reason: str, started: datetime) -> None:
        """Marks a video UNAVAILABLE with the reason."""
        video.state, video.skip_reason = VideoState.UNAVAILABLE, reason
        self._collection.save_video(video)
        self._collection.record_run(video.video_id, STAGE, "SKIPPED", started, self._clock(), reason)
