"""Tests of the post-stream comment stages: paging, outcomes, quota reserve, retries and normalization."""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pyarrow.parquet as pq
import pytest

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Operations.CommentCollectionSettings import CommentCollectionSettings
from GameChatCollector.Operations.QuotaBudget import QuotaBudget, to_quota_day
from GameChatCollector.Operations.QuotaSettings import Lane, QuotaSettings
from GameChatCollector.Sources.CommentReader import CommentReader
from GameChatCollector.Sources.YouTubeApiClient import API_ROOT, YouTubeApiClient
from GameChatCollector.Stages.CommentCollector import COMMENT_LANE, CommentCollector
from GameChatCollector.Stages.CommentNormalizer import CommentNormalizer
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.CommentRepository import CommentRepository
from GameChatCollector.Storage.RawStore import RawStore
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor

CONFIG = Path(__file__).resolve().parents[1] / "Config"
QUOTA = QuotaSettings.load(CONFIG / "ApiQuota.yaml")
# 19:00 PST, before the shared pool opens
NOW = datetime(2026, 12, 29, 3, tzinfo=UTC)
Handler = Callable[[httpx.Request], httpx.Response]


def build_comment(comment_id: str, text: str, author: str = "UCviewer", parent: str | None = None) -> dict[str, Any]:
    snippet: dict[str, Any] = {"textDisplay": text, "authorDisplayName": "@secret", "authorChannelId": {"value": author}, "likeCount": 3, "publishedAt": "2026-12-02T00:00:00Z", "updatedAt": "2026-12-02T00:00:00Z"}
    if parent:
        snippet["parentId"] = parent
    return {"kind": "youtube#comment", "id": comment_id, "snippet": snippet}


def build_thread(comment: dict[str, Any], total_replies: int = 0, replies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    thread: dict[str, Any] = {"kind": "youtube#commentThread", "id": comment["id"], "snippet": {"topLevelComment": comment, "totalReplyCount": total_replies}}
    if replies:
        thread["replies"] = {"comments": replies}
    return thread


def refuse(status: int, reason: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "errors": [{"reason": reason}]}})


class Pipeline:
    """The comment stages over a temporary catalog and a scripted API."""

    def __init__(self, root: Path, handler: Handler, **settings: Any) -> None:
        self.catalog = CatalogRepository(root / "Catalog.sqlite")
        self.collection = CollectionRepository(root / "Catalog.sqlite")
        self.comments = CommentRepository(root / "Catalog.sqlite")
        self.raw_store = RawStore(root / "Raw")
        self.requests: list[httpx.Request] = []
        limits = CommentCollectionSettings(**settings)

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        budget = QuotaBudget(QUOTA, self.catalog)
        client = YouTubeApiClient("dummy", budget, QUOTA, self.raw_store, http=httpx.Client(base_url=API_ROOT, transport=httpx.MockTransport(handle)), clock=lambda: NOW)
        self.collector = CommentCollector(self.collection, self.comments, CommentReader(client, COMMENT_LANE, limits.max_calls_per_video), self.raw_store, budget, limits, clock=lambda: NOW)
        self.output = root / "Comments"
        self.normalizer = CommentNormalizer(self.collection, self.comments, self.raw_store, self.output, AuthorPseudonymizer("k" * 16), TextFeatureExtractor(), clock=lambda: NOW)

    def add_video(self, video_id: str, state: VideoState = VideoState.ATTRIBUTED, days_ago: int = 30) -> None:
        end = NOW - timedelta(days=days_ago)
        self.collection.save_video(Video(video_id, "UCstreamer", state, NOW, actual_start=end - timedelta(hours=2), actual_end=end))


def answer_empty(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"items": []})


def test_every_page_and_missing_reply_is_read_and_normalized_without_identities(tmp_path: Path) -> None:
    inline = build_comment("t1.r1", "@tanaka それな @suzuki", parent="t1")

    def handle(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["textFormat"] == "plainText"
        if request.url.path.endswith("/comments"):
            assert params["parentId"] == "t1"
            return httpx.Response(200, json={"items": [inline, build_comment("t1.r2", "配信者です", "UCstreamer", "t1")]})
        if "pageToken" in params:
            return httpx.Response(200, json={"items": [build_thread(build_comment("t2", "マイクラ神回"))]})
        return httpx.Response(200, json={"items": [build_thread(build_comment("t1", "@everyone 草"), 2, [inline])], "nextPageToken": "p2"})

    pipeline = Pipeline(tmp_path, handle)
    pipeline.add_video("v1")
    assert pipeline.collector.collect(10).fetched == 1
    assert pipeline.catalog.load_usage(to_quota_day(NOW)) == {Lane.L2_BACKFILL: 3}
    key = pipeline.collection.find_artifact("v1", "comments")
    assert key is not None and key.startswith("Comments/v1/")
    assert len(gzip.decompress(pipeline.raw_store.resolve(key).read_bytes()).splitlines()) == 3

    report = pipeline.normalizer.normalize_pending(10)
    assert (report.videos, report.comments) == (1, 4)
    rows = {r["comment_id"]: r for r in pq.ParquetFile(pipeline.output / "video_id=v1" / "part-0.parquet").read().to_pylist()}
    assert rows["t1.r1"]["text"] == "@user それな @suzuki" and rows["t1.r1"]["parent_id"] == "t1" and rows["t1.r1"]["reply_count"] is None
    assert rows["t1"]["text"] == "@everyone 草" and rows["t1"]["reply_count"] == 2 and rows["t1"]["like_count"] == 3
    assert rows["t1.r2"]["is_owner"] and not rows["t2"]["is_owner"]
    assert rows["t2"]["author_key"] == AuthorPseudonymizer("k" * 16).pseudonymize("UCviewer") and rows["t2"]["fetched_at"] == NOW
    assert "secret" not in json.dumps(list(rows.values()), default=str)
    # each video is read once
    assert pipeline.collector.collect(10).fetched == 0 and pipeline.comments.count_by_state() == {"NORMALIZED": 1}


def test_only_old_enough_streams_with_chat_are_requested(tmp_path: Path) -> None:
    pipeline = Pipeline(tmp_path, answer_empty, min_age_days=14)
    pipeline.add_video("ok")
    pipeline.add_video("young", days_ago=13)
    pipeline.add_video("no_chat_yet", VideoState.ENDED)
    pipeline.add_video("private", VideoState.UNAVAILABLE)
    assert [v.video_id for v in pipeline.collector.list_pending()] == ["ok"]
    pipeline.collector.collect(10)
    # a stream without comments is finished but gets no file
    assert pipeline.normalizer.normalize_pending(10).videos == 1 and not pipeline.output.exists()


def test_disabled_comments_and_missing_videos_are_settled(tmp_path: Path) -> None:
    pipeline = Pipeline(tmp_path, lambda r: refuse(403, "commentsDisabled") if r.url.params["videoId"] == "off" else refuse(404, "videoNotFound"))
    pipeline.add_video("off")
    pipeline.add_video("gone")
    report = pipeline.collector.collect(10)
    assert (report.disabled, report.unavailable, report.failed) == (1, 1, 0)
    assert pipeline.collector.list_pending() == []


def test_a_failing_video_is_given_up_but_an_outage_is_not_held_against_videos(tmp_path: Path) -> None:
    is_offline = False

    def handle(request: httpx.Request) -> httpx.Response:
        if is_offline:
            raise httpx.ConnectError("offline")
        return refuse(400, "processingFailure") if request.url.params["videoId"] == "bad" else httpx.Response(200, json={"items": []})

    pipeline = Pipeline(tmp_path, handle, max_failures=2)
    pipeline.add_video("bad")
    assert [pipeline.collector.collect(10).failed for _ in range(3)] == [1, 1, 0]
    is_offline = True
    for index in range(6):
        pipeline.add_video(f"v{index}")
    report = pipeline.collector.collect(10)
    assert report.is_interrupted and report.failed == 0
    is_offline = False
    assert pipeline.collector.collect(10).fetched == 6


def test_the_reserve_is_left_and_the_call_limit_marks_truncation(tmp_path: Path) -> None:
    endless = httpx.Response(200, json={"items": [], "nextPageToken": "more"})
    allotment = QUOTA.allotment(Lane.L2_BACKFILL)
    pipeline = Pipeline(tmp_path, lambda _: endless, max_calls_per_video=5, reserve_units=allotment - 5)
    pipeline.add_video("v1")
    pipeline.add_video("v2")
    report = pipeline.collector.collect(10)
    assert report.fetched == 1 and report.is_reserve_reached and len(pipeline.requests) == 5
    row = pipeline.comments._connection.execute("SELECT is_truncated FROM video_comments").fetchone()
    assert row["is_truncated"] == 1


def test_a_quota_refusal_stops_the_run_and_keeps_the_video_pending(tmp_path: Path) -> None:
    pipeline = Pipeline(tmp_path, lambda _: refuse(403, "quotaExceeded"))
    pipeline.add_video("v1")
    assert pipeline.collector.collect(10).is_budget_exhausted
    assert len(pipeline.collector.list_pending()) == 1


def test_the_repository_config_is_valid_and_off_by_default() -> None:
    settings = CommentCollectionSettings.load(CONFIG / "CommentCollection.yaml")
    assert not settings.is_enabled and settings == CommentCollectionSettings()
    assert CommentCollectionSettings.load(CONFIG / "Missing.yaml") == settings
    with pytest.raises(ValueError):
        CommentCollectionSettings(max_calls_per_video=0)
