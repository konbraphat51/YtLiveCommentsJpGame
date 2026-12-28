"""End-to-end test of normalization, attribution, export and querying on a synthetic stream."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from GameChatCollector.Domain.Comment import CommentState
from GameChatCollector.Domain.Video import CaptureMode, CohortChannel, Video, VideoState
from GameChatCollector.Query.DatasetQuery import DatasetQuery, load_preset
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Stages.ChatNormalizer import ChatNormalizer
from GameChatCollector.Stages.CommentNormalizer import CommentNormalizer
from GameChatCollector.Stages.DatasetExporter import DatasetExporter
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.CommentRepository import CommentRepository
from GameChatCollector.Storage.RawStore import RawStore
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor

NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)
START = datetime(2026, 11, 30, 12, tzinfo=UTC)


def chat_line(index: int, offset_ms: int, text: str, name: str = "liveChatTextMessageRenderer", extra: dict[str, Any] | None = None) -> str:
    usec = int((START + timedelta(milliseconds=offset_ms)).timestamp() * 1_000_000)
    renderer = {"id": f"m{index}", "timestampUsec": str(usec), "authorExternalChannelId": f"UCviewer{index % 3}", "message": {"runs": [{"text": text}]}, **(extra or {})}
    return json.dumps({"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {name: renderer}}}], "videoOffsetTimeMsec": str(offset_ms)}}, ensure_ascii=False)


@pytest.fixture()
def dataset(tmp_path: Path) -> Path:
    catalog = tmp_path / "Data" / "Catalog.sqlite"
    CatalogRepository(catalog)
    collection = CollectionRepository(catalog)
    attribution = AttributionRepository(catalog)
    collection.upsert_channel(CohortChannel("UCstreamer", "配信者", 50000, "1.0.0", "2026-11-24", group_name="GroupA", is_vtuber=True, tags=("fps",)), NOW)
    description = "0:00 待機\n0:10:00 マイクラ\n1:00:00 マリカ"
    video = Video("vid1", "UCstreamer", VideoState.CHAT_FETCHED, NOW, title="【マイクラ→マリカ】", description=description, actual_start=START, actual_end=START + timedelta(hours=2), capture_mode=CaptureMode.REPLAY, final_metadata_at=NOW)
    collection.save_video(video)
    lines = [chat_line(0, 60_000, "こんばんは"), chat_line(1, 900_000, "マイクラ草"), chat_line(2, 1_200_000, "建築うまい"), chat_line(3, 4_000_000, "マリカ草ｗｗｗ"), chat_line(4, 7_300_000, "おつかれ")]
    lines.append(chat_line(5, 5_000_000, "スパチャ", "liveChatPaidMessageRenderer", {"purchaseAmountText": {"simpleText": "¥500"}}))
    raw = tmp_path / "Data" / "Raw" / "Chat" / "vid1" / "REPLAY.jsonl.gz"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(gzip.compress("\n".join(lines).encode("utf-8")))
    collection.record_artifact(str(raw), "vid1", "chat_replay", "x", NOW)
    config = tmp_path / "Config"
    config.mkdir()
    (config / "GameAliases.csv").write_text("alias,game_id,canonical_title\nマイクラ,g:minecraft,Minecraft\nマリカ,g:mariokart,マリオカート8 デラックス\n", encoding="utf-8")
    (config / "GameAttributes.csv").write_text("game_id,canonical_title_en,genres,platforms,release_year,publisher,is_multiplayer\ng:minecraft,Minecraft,sandbox,PC;Switch,2011,Mojang,1\n", encoding="utf-8")
    normalized = tmp_path / "Data" / "Normalized" / "Messages"
    ChatNormalizer(collection, normalized, AuthorPseudonymizer("k" * 16), TextFeatureExtractor(), clock=lambda: NOW).normalize_pending(10)
    report = AttributionStage(collection, attribution, config, clock=lambda: NOW).attribute(is_all=False)
    assert report.videos == 1
    comments = CommentRepository(catalog)
    raw_store = RawStore(tmp_path / "Data" / "Raw")
    snippet = {"textDisplay": "マリカ神回", "authorChannelId": {"value": "UCviewer1"}, "publishedAt": "2026-12-02T00:00:00Z"}
    page = {"response": {"items": [{"kind": "youtube#commentThread", "id": "c1", "snippet": {"totalReplyCount": 0, "topLevelComment": {"id": "c1", "snippet": snippet}}}]}}
    path, digest = raw_store.put_json_lines("Comments/vid1/x.jsonl", [page])
    collection.record_artifact(raw_store.to_key(path), "vid1", "comments", digest, NOW)
    comments.save_result("vid1", CommentState.FETCHED, NOW)
    comment_dir = tmp_path / "Data" / "Normalized" / "Comments"
    CommentNormalizer(collection, comments, raw_store, comment_dir, AuthorPseudonymizer("k" * 16), TextFeatureExtractor(), clock=lambda: NOW).normalize_pending(10)
    export = DatasetExporter(catalog, normalized, comment_dir, tmp_path / "Dataset", config, clock=lambda: NOW).export(alias_hash="abc")
    assert export.messages == 6 and export.comments == 1 and export.directory.name == "v20261207"
    return export.directory


def test_export_writes_fact_dimensions_and_manifest(dataset: Path) -> None:
    rows = pq.read_table(dataset / "Messages").to_pylist()
    by_id = {r["message_id"]: r for r in rows}
    assert by_id["m1"]["game_id"] == "g:minecraft" and by_id["m1"]["segment_offset_ms"] == 300_000
    assert by_id["m0"]["label_type"] == "NON_GAME" and by_id["m3"]["game_id"] == "g:mariokart"
    # a message after the stream end is clamped into the last segment
    assert by_id["m4"]["game_id"] == "g:mariokart" and by_id["m4"]["stream_offset_ratio"] == 1.0
    assert by_id["m1"]["year_month"] == "2026-11" and by_id["m1"]["channel_id"] == "UCstreamer"
    manifest = json.loads((dataset / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["row_counts"]["messages"] == 6 and manifest["cohort_size"] == 1 and manifest["alias_dictionary_hash"] == "abc"
    assert manifest["license"] == "CC-BY-SA-4.0" and "CC BY-SA 4.0" in (dataset / "LICENSE.md").read_text(encoding="utf-8")
    assert '"CC-BY-SA-4.0"' in (dataset / "DATASHEET.md").read_text(encoding="utf-8")


def test_query_filters_combine_across_axes(dataset: Path, tmp_path: Path) -> None:
    query = DatasetQuery.open(dataset)
    minecraft = query.games(aliases=["#マイクラ"]).to_arrow()
    assert sorted(minecraft.column("message_id").to_pylist()) == ["m1", "m2"]
    assert minecraft.column("game_title_en").to_pylist()[0] == "Minecraft"
    assert query.games(genres=["sandbox"]).to_arrow().num_rows == 2
    kusa = query.comments(keywords=["草"]).channels(groups=["GroupA"], is_vtuber=True).to_arrow()
    assert sorted(kusa.column("message_id").to_pylist()) == ["m1", "m3"]
    assert query.comments(types=["SUPER_CHAT"], min_amount_micros=100_000_000).to_arrow().column("amount_micros").to_pylist() == [500_000_000]
    assert query.time(max_segment_offset_ms=400_000).games(label_types=["GAME"]).to_arrow().num_rows == 1
    assert query.comments(tokens=["建築"]).to_arrow().num_rows == 1
    preset = tmp_path / "Preset.yaml"
    preset.write_text("games:\n  aliases: [マリカ]\ncolumns: [message_id, text]\n", encoding="utf-8")
    output = load_preset(preset, query).write(tmp_path / "Out" / "result.csv")
    assert output.read_text(encoding="utf-8").startswith('"message_id","text"')
    assert json.loads((tmp_path / "Out" / "result.csv.query.json").read_text(encoding="utf-8"))["rows"] == 3
    # list columns such as tokens are space-joined in CSV
    full_csv = query.comments(tokens=["建築"]).write(tmp_path / "Out" / "full.csv").read_text(encoding="utf-8")
    assert "建築" in full_csv.splitlines()[1]


def test_stats_views_aggregate_by_game(dataset: Path) -> None:
    connection = DatasetQuery.open(dataset)._require_connection()
    stats = {row[0]: row for row in connection.execute("SELECT game_id, streams, stream_hours, messages FROM v_game_stats").fetchall()}
    assert stats["g:minecraft"][1] == 1 and abs(stats["g:minecraft"][2] - 50 / 60) < 1e-9 and stats["g:minecraft"][3] == 2
    assert connection.execute("SELECT COUNT(*) FROM v_channel_game_matrix").fetchone() == (2,)


def test_comments_are_exported_with_every_game_of_the_stream(dataset: Path) -> None:
    connection = DatasetQuery.open(dataset)._require_connection()
    row = connection.execute("SELECT comment_id, video_id, channel_id, channel_title, game_ids, author_key FROM v_comments").fetchall()
    assert row == [("c1", "vid1", "UCstreamer", "配信者", ["g:minecraft", "g:mariokart"], AuthorPseudonymizer("k" * 16).pseudonymize("UCviewer1"))]
    assert connection.execute("SELECT state, comment_count, is_truncated FROM video_comments").fetchone() == ("NORMALIZED", 1, False)
    assert json.loads((dataset / "MANIFEST.json").read_text(encoding="utf-8"))["row_counts"]["comments"] == 1


def test_a_dataset_without_comments_gets_an_empty_comment_table(tmp_path: Path) -> None:
    exporter = DatasetExporter(tmp_path / "Catalog.sqlite", tmp_path, tmp_path, tmp_path, tmp_path)
    assert exporter._write_comments(tmp_path, {"video_comments": pa.table({"video_id": [], "state": [], "comment_count": []})}) == 0
    assert pq.read_table(tmp_path / "comments.parquet").schema.names[-1] == "channel_id"
