"""Tests of RSS parsing and of stream discovery from feeds and playlist backfill."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from GameChatCollector.Domain.Video import CohortChannel, VideoState
from GameChatCollector.Operations.CollectionWindow import CollectionWindow, ProcessingOrder
from GameChatCollector.Operations.PriorityRules import BackfillPriorityRule
from GameChatCollector.Operations.QuotaBudget import QuotaBudget
from GameChatCollector.Operations.QuotaSettings import QuotaSettings
from GameChatCollector.Operations.RateLimiter import RateLimiter
from GameChatCollector.Sources.RssClient import RssClient, parse_feed
from GameChatCollector.Sources.YouTubeApiClient import API_ROOT, YouTubeApiClient
from GameChatCollector.Stages.StreamDiscoverer import StreamDiscoverer
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

QUOTA = QuotaSettings.load(Path(__file__).resolve().parents[1] / "Config" / "ApiQuota.yaml")
NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)
FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
 <entry><yt:videoId>vidA</yt:videoId><title>【マイクラ】配信</title><published>2026-12-06T10:00:00+00:00</published></entry>
 <entry><yt:videoId>vidB</yt:videoId><title>雑談</title><published>2026-12-05T10:00:00+00:00</published></entry>
</feed>"""


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_discoverer(tmp_path: Path, handler: Any, window: CollectionWindow | None = None) -> tuple[StreamDiscoverer, CollectionRepository]:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    for channel_id in ("UCaaaa", "UCbbbb"):
        collection.upsert_channel(CohortChannel(channel_id, channel_id, 20000, "1.0.0", "2026-11-24"), NOW)
    transport = httpx.MockTransport(handler)
    rss = RssClient(RateLimiter(0.0), http=httpx.Client(transport=transport))
    budget = QuotaBudget(QUOTA, CatalogRepository(tmp_path / "Catalog.sqlite"))
    client = YouTubeApiClient("dummy", budget, QUOTA, RawStore(tmp_path / "Raw"), http=httpx.Client(base_url=API_ROOT, transport=transport), clock=lambda: NOW)
    discoverer = StreamDiscoverer(collection, rss, client, BackfillPriorityRule(QUOTA.priority, "s"), 30, (20,), clock=lambda: NOW, window=window)
    return discoverer, collection


def test_feed_entries_are_parsed() -> None:
    entries = parse_feed(FEED)
    assert [e.video_id for e in entries] == ["vidA", "vidB"]
    assert entries[0].published_at == datetime(2026, 12, 6, 10, tzinfo=UTC)


def test_rss_discovery_registers_new_videos_once(tmp_path: Path) -> None:
    discoverer, collection = build_discoverer(tmp_path, lambda request: httpx.Response(200, text=FEED))
    first = discoverer.discover_recent(max_channels=1)
    assert first.channels_checked == 1 and first.new_videos == 2
    # the second run reads the other channel first, because the first one was checked most recently
    second = discoverer.discover_recent(max_channels=1)
    assert second.new_videos == 0
    assert set(collection.load_rss_checks().values()) == {NOW}


def test_backfill_reads_one_slice_per_channel_and_detects_the_end(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        playlist = request.url.params["playlistId"]
        items = [{"contentDetails": {"videoId": f"{playlist}-{d}", "videoPublishedAt": iso(NOW - timedelta(days=d))}} for d in (1, 20, 45)]
        # channel aaaa has older history (a next page); channel bbbb ends here
        body: dict[str, Any] = {"items": items}
        if playlist == "UUaaaa":
            body["nextPageToken"] = "next"
        return httpx.Response(200, json=body)

    discoverer, collection = build_discoverer(tmp_path, handle)
    report = discoverer.backfill(max_channels=10, max_slices=6)
    assert report.channels_checked == 2
    # only uploads inside slice 0 (the last 30 days) are registered
    assert {v.video_id for v in collection.list_videos([VideoState.DISCOVERED])} == {"UUaaaa-1", "UUaaaa-20", "UUbbbb-1", "UUbbbb-20"}
    assert collection.load_backfill_slices() == {"UCaaaa": 1, "UCbbbb": 6}
    assert {v.discovery_source for v in collection.list_videos([VideoState.DISCOVERED])} == {"backfill"}


def test_backfill_runs_backwards_from_the_window_end_and_stops_at_its_start(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        playlist = request.url.params["playlistId"]
        items = [{"contentDetails": {"videoId": f"{playlist}-{d}", "videoPublishedAt": iso(NOW - timedelta(days=d))}} for d in (1, 20, 45)]
        return httpx.Response(200, json={"items": items, "nextPageToken": "next"})

    # window [NOW-40d, NOW-10d): slices are anchored at its end, so the 45-day-old upload is outside and the 1-day-old one is too new
    discoverer, collection = build_discoverer(tmp_path, handle, CollectionWindow(NOW - timedelta(days=40), NOW - timedelta(days=10)))
    discoverer.backfill(max_channels=10, max_slices=6)
    assert {v.video_id for v in collection.list_videos([VideoState.DISCOVERED])} == {"UUaaaa-20", "UUbbbb-20"}
    # slice 0 already reaches back past the window start, so both channels are complete
    assert collection.load_backfill_slices() == {"UCaaaa": 6, "UCbbbb": 6}


def test_random_order_backfill_reads_each_channel_back_to_the_window_start_at_once(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        playlist = request.url.params["playlistId"]
        items = [{"contentDetails": {"videoId": f"{playlist}-{d}", "videoPublishedAt": iso(NOW - timedelta(days=d))}} for d in (1, 100, 300, 400)]
        return httpx.Response(200, json={"items": items, "nextPageToken": "next"})

    window = CollectionWindow(NOW - timedelta(days=365), NOW, ProcessingOrder.RANDOM)
    discoverer, collection = build_discoverer(tmp_path, handle, window)
    discoverer.backfill(max_channels=10, max_slices=10_000)
    assert {v.video_id for v in collection.list_videos([VideoState.DISCOVERED])} == {f"UU{c}-{d}" for c in ("aaaa", "bbbb") for d in (1, 100, 300)}
    assert set(collection.load_backfill_slices().values()) == {10_000}


def test_backfill_returns_at_once_when_every_history_is_complete(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no playlist should be read")

    discoverer, collection = build_discoverer(tmp_path, handle)
    for channel_id in ("UCaaaa", "UCbbbb"):
        collection.mark_backfill_slice_done(channel_id, 6)

    report = discoverer.backfill(max_channels=10, max_slices=6)

    assert (report.channels_checked, report.new_videos, report.is_budget_exhausted) == (0, 0, False)
