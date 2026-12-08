"""Stage 4: downloads the chat replay of finished game streams into the raw store."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from GameChatCollector.Domain.Video import CaptureMode, Video, VideoState
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Sources.ChatSources import ChatSource, ChatUnavailableError
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

STAGE = "chat"
ARTIFACT_KIND = "chat_replay"
# Prefix of the scratch folders in the system temp directory (StartupCleaner removes stale ones)
SCRATCH_PREFIX = "chat_"


@dataclass
class ChatReport:
    """Result of one chat run."""

    fetched: int = 0
    unavailable: int = 0
    failed: int = 0


@dataclass(frozen=True)
class _Download:
    """Outcome of one worker-thread download."""

    started: datetime
    path: Path | None = None
    digest: str = ""
    error: str | None = None


class ChatCollector:
    """Fetches the replay of ENDED videos whose metadata is final; a video with no replay becomes UNAVAILABLE."""

    def __init__(self, collection: CollectionRepository, source: ChatSource, raw_store: RawStore, max_failures: int = 3, clock: Callable[[], datetime] | None = None, window: CollectionWindow | None = None) -> None:
        """Creates the collector.

        Args:
            collection: Collection tables.
            source: Chat downloader.
            raw_store: Where raw chat is archived.
            max_failures: Failed attempts after which a video is given up as UNAVAILABLE.
            clock: Optional clock (for tests).
            window: Broadcast period; videos outside it are not fetched, the rest go newest first.
        """
        self._collection = collection
        self._source = source
        self._raw_store = raw_store
        self._max_failures = max_failures
        self._clock = clock or (lambda: datetime.now(UTC))
        self._window = window or CollectionWindow.unbounded()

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
            if video.is_chat_replay_available:
                pending.append(video)
            else:
                self._give_up(video, "chat replay is not available", self._clock())
                report.unavailable += 1
        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = {executor.submit(self._download, video): video for video in pending}
            for future in as_completed(futures):
                if should_stop is not None and should_stop():
                    for other in futures:
                        other.cancel()
                if future.cancelled():
                    continue
                self._commit(futures[future], future.result(), report)
        return report

    def _download(self, video: Video) -> _Download:
        """Downloads and archives one video's chat; touches no catalog state, so it is safe in a worker thread."""
        started = self._clock()
        with tempfile.TemporaryDirectory(prefix=SCRATCH_PREFIX) as scratch:
            try:
                downloaded = self._source.download(video.video_id, Path(scratch))
                path, digest = self._raw_store.put_file(f"Chat/{video.video_id}/{CaptureMode.REPLAY.value}.jsonl", downloaded)
            except ChatUnavailableError as error:
                return _Download(started, error=str(error)[:500])
        return _Download(started, path=path, digest=digest)

    def _commit(self, video: Video, result: _Download, report: ChatReport) -> None:
        """Records a download result and moves the video to CHAT_FETCHED, or counts the failure."""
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
