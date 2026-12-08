"""Tests of the metadata stage: state transitions, lane split and the final watch-page read."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Operations.PriorityRules import OperationalPriorityRule
from GameChatCollector.Operations.QuotaBudget import QuotaBudget, to_quota_day
from GameChatCollector.Operations.QuotaSettings import Lane, QuotaSettings
from GameChatCollector.Operations.RateLimiter import RateLimiter
from GameChatCollector.Sources.WatchPageScraper import WatchPageScraper
from GameChatCollector.Sources.YouTubeApiClient import API_ROOT, YouTubeApiClient
from GameChatCollector.Stages.MetadataCollector import MetadataCollector, apply_api_item
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore

QUOTA = QuotaSettings.load(Path(__file__).resolve().parents[1] / "Config" / "ApiQuota.yaml")
NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)
CARD = {"videoAttributesSectionViewModel": {"videoAttributeViewModels": [{"videoAttributeViewModel": {"title": "マインクラフト", "onTap": {"innertubeCommand": {"browseEndpoint": {"browseId": "UCminecraft"}}}}}], "footerButton": {"buttonViewModel": {"iconName": "GAMING_LOGO"}}}}
INITIAL_DATA = {"contents": {"twoColumnWatchNextResults": {"conversationBar": {"liveChatRenderer": {}}}}, "engagementPanels": [CARD]}


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_item(video_id: str, end: datetime | None, start: datetime | None = None, category: str = "20", is_live: bool = True) -> dict[str, Any]:
    item: dict[str, Any] = {"id": video_id, "snippet": {"title": f"【マイクラ】{video_id}", "description": "0:00 開始", "categoryId": category, "publishedAt": iso(NOW - timedelta(days=2))}}
    if is_live:
        live: dict[str, str] = {"scheduledStartTime": iso(NOW + timedelta(hours=5))}
        if start:
            live["actualStartTime"] = iso(start)
        if end:
            live["actualEndTime"] = iso(end)
        item["liveStreamingDetails"] = live
    return item


def test_api_items_move_videos_through_the_state_machine() -> None:
    def fresh() -> Video:
        return Video("v", "UCa", VideoState.DISCOVERED, NOW)

    cases = [
        (None, VideoState.UNAVAILABLE),
        (build_item("v", None, is_live=False), VideoState.SKIPPED),
        (build_item("v", None), VideoState.UPCOMING),
        (build_item("v", None, start=NOW), VideoState.LIVE),
        (build_item("v", NOW, start=NOW - timedelta(hours=2)), VideoState.ENDED),
        (build_item("v", NOW, start=NOW - timedelta(hours=2), category="22"), VideoState.SKIPPED),
    ]
    for item, expected in cases:
        video = fresh()
        apply_api_item(video, item, (20,), NOW)
        assert video.state is expected


def test_collect_refreshes_by_lane_and_reads_the_watch_page_after_the_grace_period(tmp_path: Path) -> None:
    old_end, recent_end = NOW - timedelta(days=10), NOW - timedelta(minutes=30)
    items = {"old": build_item("old", old_end, old_end - timedelta(hours=3)), "recent": build_item("recent", recent_end, recent_end - timedelta(hours=1))}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.youtube.com":
            html = f"<script>var ytInitialData = {json.dumps(INITIAL_DATA)};</script>"
            return httpx.Response(200, text=html)
        ids = request.url.params["id"].split(",")
        return httpx.Response(200, json={"items": [items[i] for i in ids if i in items]})

    transport = httpx.MockTransport(handle)
    catalog = CatalogRepository(tmp_path / "Catalog.sqlite")
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    collection.add_discovered_videos("UCa", [("old", None)], NOW, source="backfill")
    collection.add_discovered_videos("UCa", [("recent", None), ("gone", None)], NOW, source="rss")
    client = YouTubeApiClient("dummy", QuotaBudget(QUOTA, catalog), QUOTA, RawStore(tmp_path / "Raw"), http=httpx.Client(base_url=API_ROOT, transport=transport), clock=lambda: NOW)
    scraper = WatchPageScraper(RateLimiter(0.0), http=httpx.Client(transport=transport))
    collector = MetadataCollector(collection, client, scraper, RawStore(tmp_path / "Raw"), OperationalPriorityRule(QUOTA.priority, "s"), 2, (20,), clock=lambda: NOW)

    report = collector.collect(max_videos=10)

    assert report.api_videos == 3 and report.watch_pages == 1
    old, recent, gone = (collection.get_video(v) for v in ("old", "recent", "gone"))
    assert old is not None and old.state is VideoState.ENDED and old.final_metadata_at == NOW
    assert old.game_card_title == "マインクラフト" and old.game_card_channel_id == "UCminecraft" and old.is_chat_replay_available is True
    # the recent stream is still inside its grace period, so its watch page is not read yet
    assert recent is not None and recent.state is VideoState.ENDED and recent.final_metadata_at is None
    assert gone is not None and gone.state is VideoState.UNAVAILABLE
    usage = catalog.load_usage(to_quota_day(NOW))
    assert usage[Lane.L1_OPERATIONAL] == 1 and usage[Lane.L2_BACKFILL] == 1
    assert collection.find_artifact("old", "watch_page") is not None


def test_watch_pages_are_read_only_until_enough_videos_wait_for_chat(tmp_path: Path) -> None:
    ends = {f"v{i}": NOW - timedelta(days=10 + i) for i in range(3)}
    items = {video_id: build_item(video_id, end, end - timedelta(hours=2)) for video_id, end in ends.items()}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.youtube.com":
            return httpx.Response(200, text=f"<script>var ytInitialData = {json.dumps(INITIAL_DATA)};</script>")
        return httpx.Response(200, json={"items": [items[i] for i in request.url.params["id"].split(",") if i in items]})

    transport = httpx.MockTransport(handle)
    catalog = CatalogRepository(tmp_path / "Catalog.sqlite")
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    collection.add_discovered_videos("UCa", [(v, None) for v in ends], NOW, source="backfill")
    client = YouTubeApiClient("dummy", QuotaBudget(QUOTA, catalog), QUOTA, RawStore(tmp_path / "Raw"), http=httpx.Client(base_url=API_ROOT, transport=transport), clock=lambda: NOW)
    scraper = WatchPageScraper(RateLimiter(0.0), http=httpx.Client(transport=transport))
    collector = MetadataCollector(collection, client, scraper, RawStore(tmp_path / "Raw"), OperationalPriorityRule(QUOTA.priority, "s"), 2, (20,), clock=lambda: NOW)

    report = collector.collect(max_videos=10, ready_target=2)

    assert report.api_videos == 3 and report.watch_pages == 2
    # the newest streams are finished first
    finished = {v for v in ends if (video := collection.get_video(v)) is not None and video.final_metadata_at is not None}
    assert finished == {"v0", "v1"}
