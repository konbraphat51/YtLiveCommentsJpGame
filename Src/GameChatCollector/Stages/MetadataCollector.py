"""Stage 3: keeps video metadata current (videos.list) and reads the game card and chat replay flag after a stream ends."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from GameChatCollector.Domain.Channel import parse_api_datetime
from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Operations.PriorityRules import OperationalItem, OperationalKind, OperationalPriorityRule
from GameChatCollector.Operations.QuotaBudget import QuotaExhaustedError
from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Operations.YouTubeBudget import YouTubeRequestBudget, YouTubeRequestKind
from GameChatCollector.Sources.WatchPageScraper import WatchPageBlockedError, WatchPageScraper, parse_watch_facts
from GameChatCollector.Sources.YouTubeApiClient import YouTubeApiClient
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

STAGE = "metadata"


@dataclass
class MetadataReport:
    """Result of one metadata run."""

    api_videos: int = 0
    watch_pages: int = 0
    states: dict[str, int] = field(default_factory=dict)
    is_budget_exhausted: bool = False
    is_blocked: bool = False
    # the hourly YouTube budget ran out before every due watch page was read
    is_throttled: bool = False


def apply_api_item(video: Video, item: dict[str, Any] | None, game_category_ids: tuple[int, ...], now: datetime) -> None:
    """Updates a video from its videos.list item and moves it through the state machine.

    Args:
        video: The tracked video (changed in place).
        item: Its videos.list item, or None if the API no longer returns it.
        game_category_ids: Categories counted as game streams.
        now: Fetch time.
    """
    video.metadata_fetched_at = now
    if item is None:
        video.state, video.skip_reason = VideoState.UNAVAILABLE, "not returned by videos.list (private or deleted)"
        return
    snippet = item.get("snippet", {})
    live = item.get("liveStreamingDetails")
    category = snippet.get("categoryId")
    video.title = snippet.get("title", video.title)
    video.description = snippet.get("description", video.description)
    video.published_at = parse_api_datetime(snippet.get("publishedAt")) or video.published_at
    video.category_id = int(category) if category is not None else None
    if not live:
        video.state, video.skip_reason = VideoState.SKIPPED, "not a live stream"
        return
    video.scheduled_start = parse_api_datetime(live.get("scheduledStartTime"))
    video.actual_start = parse_api_datetime(live.get("actualStartTime"))
    video.actual_end = parse_api_datetime(live.get("actualEndTime"))
    if video.actual_end is not None:
        is_game = video.category_id in game_category_ids
        video.state, video.skip_reason = (VideoState.ENDED, None) if is_game else (VideoState.SKIPPED, f"category {video.category_id} is not a game category")
    elif video.actual_start is not None:
        video.state = VideoState.LIVE
    else:
        video.state = VideoState.UPCOMING


class MetadataCollector:
    """Refreshes metadata in OperationalPriorityRule order; backfilled videos are charged to lane L2."""

    def __init__(
        self,
        collection: CollectionRepository,
        client: YouTubeApiClient,
        scraper: WatchPageScraper,
        raw_store: RawStore,
        rule: OperationalPriorityRule,
        grace_hours: float,
        game_category_ids: tuple[int, ...],
        clock: Callable[[], datetime] | None = None,
        window: CollectionWindow | None = None,
        youtube_budget: YouTubeRequestBudget | None = None,
    ) -> None:
        """Creates the collector.

        Args:
            collection: Collection tables.
            client: Data API client.
            scraper: Watch-page reader.
            raw_store: Where extracted ytInitialData is archived.
            rule: L1 ordering.
            grace_hours: Hours after actualEndTime before the final refetch.
            game_category_ids: Categories counted as game streams.
            clock: Optional clock (for tests).
            window: Broadcast period; videos outside it are left untouched, the rest go newest first.
            youtube_budget: Hourly cap on YouTube work shared with the other stages (default: unlimited).
        """
        self._collection = collection
        self._client = client
        self._scraper = scraper
        self._raw_store = raw_store
        self._rule = rule
        self._grace = timedelta(hours=grace_hours)
        self._game_category_ids = game_category_ids
        self._clock = clock or (lambda: datetime.now(UTC))
        self._window = window or CollectionWindow.unbounded()
        self._youtube_budget = youtube_budget or YouTubeRequestBudget(None)

    def collect(self, max_videos: int, ready_target: int | None = None) -> MetadataReport:
        """Refreshes up to max_videos videos through the API, then finishes those whose grace period has passed.

        Args:
            max_videos: Videos refreshed through the Data API.
            ready_target: Stop reading watch pages once this many finished videos wait for chat (None: read every due page).
        """
        now = self._clock()
        report = MetadataReport()
        operational, backfill = self._plan(now)
        try:
            self._refresh(operational[:max_videos], Lane.L1_OPERATIONAL, now, report)
            self._refresh(backfill[: max(0, max_videos - len(operational))], Lane.L2_BACKFILL, now, report)
        except QuotaExhaustedError:
            report.is_budget_exhausted = True
        ended = self._window.select(self._collection.list_videos([VideoState.ENDED]))
        # watch pages are read only as far ahead of the chat stage as needed, to keep YouTube requests low
        ready = sum(1 for video in ended if video.final_metadata_at is not None)
        for video in ended:
            if ready_target is not None and ready >= ready_target:
                break
            if video.final_metadata_at is None and video.actual_end is not None and now - video.actual_end >= self._grace and video.metadata_fetched_at is not None and video.metadata_fetched_at >= video.actual_end + self._grace:
                if not self._youtube_budget.try_spend(YouTubeRequestKind.WATCH_PAGE):
                    report.is_throttled = True
                    break
                try:
                    self._finish(video, now)
                    report.watch_pages += 1
                    ready += 1
                except WatchPageBlockedError:
                    report.is_blocked = True
                    break
        report.states = self._collection.count_videos_by_state()
        return report

    def _plan(self, now: datetime) -> tuple[list[Video], list[Video]]:
        """Returns (L1 videos in priority order, L2 backfill videos newest broadcast first), both inside the window."""
        videos = {v.video_id: v for v in self._window.select(self._collection.list_videos([VideoState.DISCOVERED, VideoState.UPCOMING, VideoState.LIVE, VideoState.ENDED]))}
        items: list[OperationalItem] = []
        backfill: list[Video] = []
        for video in videos.values():
            if video.state is VideoState.DISCOVERED:
                if video.discovery_source == "backfill":
                    backfill.append(video)
                else:
                    items.append(OperationalItem(video.video_id, OperationalKind.NEW_VIDEO, video.discovered_at))
            elif video.state in (VideoState.UPCOMING, VideoState.LIVE):
                items.append(OperationalItem(video.video_id, OperationalKind.LIVE_CHECK, video.scheduled_start or now, is_live=video.state is VideoState.LIVE))
            elif video.final_metadata_at is None and video.actual_end is not None and (video.metadata_fetched_at is None or video.metadata_fetched_at < video.actual_end + self._grace):
                items.append(OperationalItem(video.video_id, OperationalKind.FINAL_REFETCH, video.actual_end))
        return [videos[i.video_id] for i in self._rule.order(items, now)], backfill

    def _refresh(self, videos: list[Video], lane: Lane, now: datetime, report: MetadataReport) -> None:
        """Calls videos.list for the videos (50 per call) and applies the results."""
        if not videos:
            return
        found = {item["id"]: item for item in self._client.list_videos([v.video_id for v in videos], lane)}
        for video in videos:
            apply_api_item(video, found.get(video.video_id), self._game_category_ids, now)
            self._collection.save_video(video)
            self._collection.record_run(video.video_id, STAGE, "OK", now, self._clock())
            report.api_videos += 1

    def _finish(self, video: Video, now: datetime) -> None:
        """Reads the watch page once the archive is final and stores the game card and replay flag."""
        data = self._scraper.fetch_initial_data(video.video_id)
        path = self._raw_store.put_json("WatchPage", data, {"video_id": video.video_id}, now)
        self._collection.record_artifact(self._raw_store.to_key(path), video.video_id, "watch_page", hashlib.sha256(path.read_bytes()).hexdigest(), now)
        facts = parse_watch_facts(video.video_id, data)
        video.game_card_title, video.game_card_channel_id = facts.game_card_title, facts.game_card_browse_id
        video.is_chat_replay_available = facts.is_chat_replay_available
        video.final_metadata_at = now
        self._collection.save_video(video)
