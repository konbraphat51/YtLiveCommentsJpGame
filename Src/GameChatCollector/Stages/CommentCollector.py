"""Downloads the comments posted under finished streams, once per video, and stores the raw responses."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from GameChatCollector.Domain.Comment import CommentState
from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Operations.CommentCollectionSettings import CommentCollectionSettings
from GameChatCollector.Operations.QuotaBudget import QuotaBudget, QuotaExhaustedError
from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Sources.CommentReader import CommentReader
from GameChatCollector.Sources.YouTubeApiClient import CommentsDisabledError, VideoNotFoundError
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.CommentRepository import CommentRepository
from GameChatCollector.Storage.RawStore import RawStore

STAGE = "comments"
ARTIFACT_KIND = "comments"
COMMENT_LANE = Lane.L2_BACKFILL
# videos whose chat was obtained, that is, the streams that make up the dataset
TARGET_STATES = (VideoState.CHAT_FETCHED, VideoState.NORMALIZED, VideoState.ATTRIBUTED)
# this many failures in a row point to the network or the API, not to the videos
MAX_CONSECUTIVE_FAILURES = 5


@dataclass
class CommentReport:
    """Result of one comment run."""

    fetched: int = 0
    disabled: int = 0
    unavailable: int = 0
    failed: int = 0
    # the lane is down to the units reserved for metadata
    is_reserve_reached: bool = False
    # the lane or the daily quota ran out in the middle of a video
    is_budget_exhausted: bool = False
    # too many failures in a row; they are not held against the videos
    is_interrupted: bool = False


class CommentCollector:
    """Writes Raw/Comments/{video_id}/{timestamp}.jsonl.gz (one API response per line) in the window's order."""

    def __init__(
        self,
        collection: CollectionRepository,
        comments: CommentRepository,
        reader: CommentReader,
        raw_store: RawStore,
        budget: QuotaBudget,
        settings: CommentCollectionSettings,
        window: CollectionWindow | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Creates the collector.

        Args:
            collection: Collection tables.
            comments: Comment table.
            reader: Reads the comments of one video.
            raw_store: Where responses are archived.
            budget: Quota budget, checked before each video.
            settings: Age, reserve and failure limits.
            window: Broadcast period and processing order.
            clock: Optional clock (for tests).
        """
        self._collection = collection
        self._comments = comments
        self._reader = reader
        self._raw_store = raw_store
        self._budget = budget
        self._settings = settings
        self._window = window or CollectionWindow.unbounded()
        self._clock = clock or (lambda: datetime.now(UTC))

    def collect(self, max_videos: int, is_stop_requested: Callable[[], bool] = lambda: False) -> CommentReport:
        """Reads the comments of up to max_videos streams that have none yet."""
        report = CommentReport()
        # checked first, because listing the pending videos reads the whole videos table
        if self._is_reserve_reached():
            report.is_reserve_reached = True
            return report
        streak: list[tuple[Video, datetime, str]] = []
        for video in self.list_pending()[:max_videos]:
            if is_stop_requested():
                break
            if self._is_reserve_reached():
                report.is_reserve_reached = True
                break
            started = self._clock()
            try:
                self._collect_video(video, started, report)
            except QuotaExhaustedError:
                report.is_budget_exhausted = True
                break
            except (httpx.HTTPError, ValueError) as error:
                streak.append((video, started, str(error)[:500]))
                if len(streak) >= MAX_CONSECUTIVE_FAILURES:
                    report.is_interrupted = True
                    return report
                continue
            self._record_failures(streak, report)
        self._record_failures(streak, report)
        return report

    def list_pending(self) -> list[Video]:
        """Returns the dataset's streams that are old enough and still need a request, in the window's order."""
        settled = self._comments.list_settled_ids(self._settings.max_failures)
        latest_end = self._clock() - timedelta(days=self._settings.min_age_days)
        videos = self._collection.list_videos(TARGET_STATES)
        return self._window.select(v for v in videos if v.video_id not in settled and v.actual_end is not None and v.actual_end <= latest_end)

    def _is_reserve_reached(self) -> bool:
        """Tells whether only the units reserved for metadata are left."""
        return self._budget.remaining(COMMENT_LANE, self._clock()) <= self._settings.reserve_units

    def _collect_video(self, video: Video, started: datetime, report: CommentReport) -> None:
        """Requests one video and stores its outcome."""
        try:
            result = self._reader.read(video.video_id)
        except CommentsDisabledError:
            self._save(video, CommentState.DISABLED, started)
            report.disabled += 1
            return
        except VideoNotFoundError:
            self._save(video, CommentState.UNAVAILABLE, started)
            report.unavailable += 1
            return
        self._archive(video.video_id, result.pages, started)
        self._save(video, CommentState.FETCHED, started, result.is_truncated)
        report.fetched += 1

    def _archive(self, video_id: str, pages: list[dict[str, Any]], fetched_at: datetime) -> None:
        """Writes the responses as one raw file and registers it."""
        path, digest = self._raw_store.put_json_lines(f"Comments/{video_id}/{fetched_at:%Y%m%dT%H%M%S}.jsonl", pages)
        self._collection.record_artifact(self._raw_store.to_key(path), video_id, ARTIFACT_KIND, digest, fetched_at)

    def _save(self, video: Video, state: CommentState, started: datetime, is_truncated: bool = False) -> None:
        """Stores the outcome of one video and logs the run."""
        self._comments.save_result(video.video_id, state, started, is_truncated)
        self._collection.record_run(video.video_id, STAGE, "OK" if state is CommentState.FETCHED else "SKIPPED", started, self._clock(), None if state is CommentState.FETCHED else state.value)

    def _record_failures(self, streak: list[tuple[Video, datetime, str]], report: CommentReport) -> None:
        """Counts the failures collected so far against their videos and empties the list."""
        for video, started, error in streak:
            self._comments.add_failure(video.video_id, started)
            self._collection.record_run(video.video_id, STAGE, "FAILED", started, self._clock(), error)
            report.failed += 1
        streak.clear()
