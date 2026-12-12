"""Stage 2: finds uploads of cohort channels, from RSS (no quota) and from the uploads playlist backfill (lane L2)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from GameChatCollector.Domain.Channel import parse_api_datetime
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Operations.PriorityRules import BackfillPriorityRule, BackfillState
from GameChatCollector.Operations.QuotaBudget import QuotaExhaustedError
from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Sources.RssClient import RssClient
from GameChatCollector.Sources.YouTubeApiClient import YouTubeApiClient
from GameChatCollector.Storage.CollectionRepository import CollectionRepository

# Page limit when one backfill call reads a channel back to the window start (50 items per page)
WHOLE_WINDOW_MAX_PAGES = 100


@dataclass(frozen=True)
class DiscoveryReport:
    """Result of one discovery run."""

    channels_checked: int
    new_videos: int
    failed_channels: int = 0
    is_budget_exhausted: bool = False


class StreamDiscoverer:
    """Registers new uploads as DISCOVERED; it never decides whether a video is a game stream."""

    def __init__(
        self,
        collection: CollectionRepository,
        rss: RssClient,
        client: YouTubeApiClient | None,
        backfill_rule: BackfillPriorityRule,
        slice_days: int,
        game_category_ids: tuple[int, ...],
        clock: Callable[[], datetime] | None = None,
        window: CollectionWindow | None = None,
    ) -> None:
        """Creates the discoverer.

        Args:
            collection: Collection tables.
            rss: Feed reader.
            client: Data API client; needed only for backfill.
            backfill_rule: L2 ordering (time-sliced round-robin).
            slice_days: Length of one backfill slice.
            game_category_ids: Categories counted as game streams when balancing backfill.
            clock: Optional clock (for tests).
            window: Broadcast period; backfill slices run backwards from its end and stop at its start.
        """
        self._collection = collection
        self._rss = rss
        self._client = client
        self._backfill_rule = backfill_rule
        self._slice_days = slice_days
        self._game_category_ids = game_category_ids
        self._clock = clock or (lambda: datetime.now(UTC))
        self._window = window or CollectionWindow.unbounded()

    def discover_recent(self, max_channels: int) -> DiscoveryReport:
        """Reads the feeds of up to max_channels active channels, least recently checked first."""
        checks = self._collection.load_rss_checks()
        oldest = datetime.min.replace(tzinfo=UTC)
        channel_ids = sorted(checks, key=lambda c: (checks[c] or oldest, c))[:max_channels]
        new = failed = 0
        for channel_id in channel_ids:
            try:
                entries = self._rss.fetch_entries(channel_id)
            except httpx.HTTPError:
                failed += 1
                continue
            now = self._clock()
            new += self._collection.add_discovered_videos(channel_id, [(e.video_id, e.published_at) for e in entries], now, source="rss")
            self._collection.mark_rss_checked(channel_id, now)
        return DiscoveryReport(len(channel_ids), new, failed)

    def backfill(self, max_channels: int, max_slices: int) -> DiscoveryReport:
        """Collects the next history slice for up to max_channels channels, in BackfillPriorityRule order.

        Args:
            max_channels: Channels to process in this run.
            max_slices: Slices after which a channel's history is considered complete.
        """
        if self._client is None:
            raise RuntimeError("backfill needs a Data API client")
        now = self._clock()
        slices = self._collection.load_backfill_slices()
        # the game-hours sum reads every video, so skip it when no channel has history left
        if all(k >= max_slices for k in slices.values()):
            return DiscoveryReport(0, 0)
        hours = self._collection.load_collected_game_hours(self._game_category_ids)
        states = [BackfillState(c, k, hours.get(c, 0.0), k < max_slices) for c, k in slices.items()]
        checked = new = 0
        anchor = min(now, self._window.end) if self._window.end else now
        for state in self._backfill_rule.order(states, now)[:max_channels]:
            since = anchor - timedelta(days=self._slice_days * (state.next_slice_index + 1))
            max_pages = 20
            if self._window.needs_whole_window_discovery and self._window.start is not None:
                since, max_pages = self._window.start, WHOLE_WINDOW_MAX_PAGES
            try:
                result = self._client.read_playlist_since("UU" + state.channel_id[2:], since, max_pages=max_pages, lane=Lane.L2_BACKFILL)
            except QuotaExhaustedError:
                return DiscoveryReport(checked, new, is_budget_exhausted=True)
            pairs = []
            for item in result.items:
                details = item.get("contentDetails", {})
                published = parse_api_datetime(details.get("videoPublishedAt"))
                if details.get("videoId") and (published is None or (published >= since and self._window.contains(published))):
                    pairs.append((details["videoId"], published))
            new += self._collection.add_discovered_videos(state.channel_id, pairs, now, source="backfill")
            is_window_done = self._window.start is not None and since <= self._window.start
            done = max_slices if not result.has_more or is_window_done else state.next_slice_index + 1
            self._collection.mark_backfill_slice_done(state.channel_id, done)
            checked += 1
        return DiscoveryReport(checked, new)
