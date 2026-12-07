"""Stage 4: downloads the chat replay of finished game streams into the raw store."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from GameChatCollector.Domain.Video import CaptureMode, Video, VideoState
from GameChatCollector.Sources.ChatSources import ChatSource, ChatUnavailableError
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

STAGE = "chat"
ARTIFACT_KIND = "chat_replay"


@dataclass
class ChatReport:
    """Result of one chat run."""

    fetched: int = 0
    unavailable: int = 0
    failed: int = 0


class ChatCollector:
    """Fetches the replay of ENDED videos whose metadata is final; a video with no replay becomes UNAVAILABLE."""

    def __init__(self, collection: CollectionRepository, source: ChatSource, raw_store: RawStore, max_failures: int = 3, clock: Callable[[], datetime] | None = None) -> None:
        """Creates the collector.

        Args:
            collection: Collection tables.
            source: Chat downloader.
            raw_store: Where raw chat is archived.
            max_failures: Failed attempts after which a video is given up as UNAVAILABLE.
            clock: Optional clock (for tests).
        """
        self._collection = collection
        self._source = source
        self._raw_store = raw_store
        self._max_failures = max_failures
        self._clock = clock or (lambda: datetime.now(UTC))

    def list_ready(self) -> list[Video]:
        """Returns ENDED videos whose final metadata (game card, replay flag) has been read, shortest stream first."""
        ready = [v for v in self._collection.list_videos([VideoState.ENDED]) if v.final_metadata_at is not None]
        return sorted(ready, key=lambda v: (v.duration_ms or 0, v.video_id))

    def collect(self, max_videos: int) -> ChatReport:
        """Fetches the chat of up to max_videos ready videos."""
        report = ChatReport()
        for video in self.list_ready()[:max_videos]:
            self._collect_one(video, report)
        return report

    def _collect_one(self, video: Video, report: ChatReport) -> None:
        """Fetches one video's chat and moves it to CHAT_FETCHED or UNAVAILABLE."""
        started = self._clock()
        if not video.is_chat_replay_available:
            self._give_up(video, "chat replay is not available", started)
            report.unavailable += 1
            return
        with tempfile.TemporaryDirectory(prefix="chat_") as scratch:
            try:
                downloaded = self._source.download(video.video_id, Path(scratch))
                path, digest = self._raw_store.put_file(f"Chat/{video.video_id}/{CaptureMode.REPLAY.value}.jsonl", downloaded)
            except ChatUnavailableError as error:
                self._collection.record_run(video.video_id, STAGE, "FAILED", started, self._clock(), str(error)[:500])
                if self._collection.count_failures(video.video_id, STAGE) >= self._max_failures:
                    self._give_up(video, f"chat download failed {self._max_failures} times", started)
                    report.unavailable += 1
                else:
                    report.failed += 1
                return
        finished = self._clock()
        self._collection.record_artifact(str(path), video.video_id, ARTIFACT_KIND, digest, finished)
        video.state, video.capture_mode = VideoState.CHAT_FETCHED, CaptureMode.REPLAY
        self._collection.save_video(video)
        self._collection.record_run(video.video_id, STAGE, "OK", started, finished)
        report.fetched += 1

    def _give_up(self, video: Video, reason: str, started: datetime) -> None:
        """Marks a video UNAVAILABLE with the reason."""
        video.state, video.skip_reason = VideoState.UNAVAILABLE, reason
        self._collection.save_video(video)
        self._collection.record_run(video.video_id, STAGE, "SKIPPED", started, self._clock(), reason)
