"""Chooses the videos the vision stages process, by state and by VISION_RUN_POLICY."""

from __future__ import annotations

from collections.abc import Callable

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Domain.Vision import RunPolicy
from GameChatCollector.Storage.CollectionRepository import CollectionRepository

FINISHED_STATES = (VideoState.ENDED, VideoState.CHAT_FETCHED, VideoState.NORMALIZED, VideoState.ATTRIBUTED)


class VisionVideoSelector:
    """Finished streams with a known length, shortest first (cheapest per video)."""

    def __init__(self, collection: CollectionRepository, policy: RunPolicy, has_game_chapters: Callable[[Video], bool]) -> None:
        """Creates the selector.

        Args:
            collection: Collection tables.
            policy: ALWAYS, or NO_CHAPTERS to skip videos whose description has game chapters.
            has_game_chapters: Tells whether a video has chapters that name a game.
        """
        self._collection = collection
        self._policy = policy
        self._has_game_chapters = has_game_chapters

    def list_eligible(self) -> list[Video]:
        """Returns the videos that may get frames and judgments, shortest first."""
        videos = [v for v in self._collection.list_videos(FINISHED_STATES) if v.duration_ms and v.duration_ms > 0]
        if self._policy is RunPolicy.NO_CHAPTERS:
            videos = [v for v in videos if not self._has_game_chapters(v)]
        return sorted(videos, key=lambda v: (v.duration_ms or 0, v.video_id))
