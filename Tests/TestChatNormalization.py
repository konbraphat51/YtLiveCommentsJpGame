"""Tests of chat parsing, text features, pseudonymization and the normalization stage."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from GameChatCollector.Domain.Video import CaptureMode, Video, VideoState
from GameChatCollector.Stages.ChatNormalizer import ChatNormalizer
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.ChatMessageParser import MessageType, parse_amount, parse_member_months, parse_replay_line
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor, normalize_text

NOW = datetime(2026, 12, 7, 3, tzinfo=UTC)
MEMBER_BADGE = {"liveChatAuthorBadgeRenderer": {"customThumbnail": {}, "tooltip": "メンバー（1 年 2 か月）"}}
MOD_BADGE = {"liveChatAuthorBadgeRenderer": {"icon": {"iconType": "MODERATOR"}, "tooltip": "Moderator"}}


def line(offset: int, name: str, renderer: dict[str, Any]) -> dict[str, Any]:
    return {"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {name: renderer}}}], "videoOffsetTimeMsec": str(offset)}}


TEXT = line(
    61000,
    "liveChatTextMessageRenderer",
    {
        "id": "m1",
        "timestampUsec": "1796613283044158",
        "authorExternalChannelId": "UCviewer",
        "authorBadges": [MEMBER_BADGE, MOD_BADGE],
        "message": {"runs": [{"text": "草ｗｗｗｗｗ "}, {"emoji": {"emojiId": "UC/abc", "shortcuts": [":_kusa:"], "isCustomEmoji": True}}]},
    },
)
SUPER_CHAT = line(120000, "liveChatPaidMessageRenderer", {"id": "m2", "timestampUsec": "1796613290000000", "authorExternalChannelId": "UCrich", "purchaseAmountText": {"simpleText": "¥1,000"}, "message": {"runs": [{"text": "マイクラ最高"}]}})
PLACEHOLDER = line(130000, "liveChatPlaceholderItemRenderer", {"id": "p1", "timestampUsec": "1796613291000000"})


def test_renderers_are_parsed_into_typed_messages() -> None:
    text = next(parse_replay_line(TEXT))
    assert text.message_type is MessageType.TEXT and text.video_offset_ms == 61000
    assert text.text == "草ｗｗｗｗｗ :_kusa:" and text.emoji_ids == ("UC/abc",)
    assert text.is_member and text.member_months == 14 and text.is_moderator and not text.is_owner
    paid = next(parse_replay_line(SUPER_CHAT))
    assert paid.message_type is MessageType.SUPER_CHAT and paid.amount_micros == 1_000_000_000 and paid.currency == "JPY"
    assert list(parse_replay_line(PLACEHOLDER)) == []
    gift = next(parse_replay_line(line(0, "liveChatSponsorshipsGiftRedemptionAnnouncementRenderer", {"id": "g1", "message": {"runs": [{"text": "received a gift membership by @someone123"}]}})))
    assert gift.message_type is MessageType.GIFT and gift.text == "received a gift membership by @user"


def test_amounts_and_member_months_cover_common_formats() -> None:
    assert parse_amount("NT$75.00") == (75_000_000, "TWD")
    assert parse_amount("$5.00") == (5_000_000, "USD")
    assert parse_amount("PHP 100.00") == (100_000_000, "PHP")
    assert parse_member_months("Member (6 months)") == 6
    assert parse_member_months("New member") == 0


def test_text_features_normalize_and_tokenize() -> None:
    assert normalize_text("ＷＷＷＷＷ草") == "www草"
    features = TextFeatureExtractor().extract("マイクラ楽しすぎて草 :_kusa:")
    assert "マイクラ" in features.tokens and "楽しい" in features.tokens and not any(":" in t for t in features.tokens)


def test_pseudonymizer_is_stable_and_keyed() -> None:
    first, second = AuthorPseudonymizer("a" * 16), AuthorPseudonymizer("b" * 16)
    assert first.pseudonymize("UCviewer") == first.pseudonymize("UCviewer") != second.pseudonymize("UCviewer")
    assert first.pseudonymize(None) is None


def test_normalizer_writes_deduplicated_parquet(tmp_path: Path) -> None:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    raw = tmp_path / "Raw" / "Chat" / "v1" / "REPLAY.jsonl.gz"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(gzip.compress("\n".join(json.dumps(x) for x in [SUPER_CHAT, TEXT, TEXT, PLACEHOLDER]).encode("utf-8") + b"\nnot json\n"))
    collection.record_artifact(str(raw), "v1", "chat_replay", "x", NOW)
    collection.save_video(Video("v1", "UCa", VideoState.CHAT_FETCHED, NOW, capture_mode=CaptureMode.REPLAY))
    normalizer = ChatNormalizer(collection, tmp_path / "Normalized", AuthorPseudonymizer("s" * 16), TextFeatureExtractor(), clock=lambda: NOW)

    report = normalizer.normalize_pending(max_videos=5)

    assert report.videos == 1 and report.messages == 2
    table = pq.read_table(normalizer.output_path("v1")).to_pylist()
    assert [r["message_id"] for r in table] == ["m1", "m2"]
    assert table[0]["author_key"] != "UCviewer" and table[0]["text_norm"].startswith("草www")
    assert table[1]["amount_micros"] == 1_000_000_000 and table[1]["capture_mode"] == "REPLAY"
    video = collection.get_video("v1")
    assert video is not None and video.state is VideoState.NORMALIZED
