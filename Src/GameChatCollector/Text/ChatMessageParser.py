"""Parses yt-dlp live_chat lines (replayChatItemAction) into flat chat messages; pure, no I/O."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class MessageType(StrEnum):
    """Kinds of chat items kept in the dataset."""

    TEXT = "TEXT"
    SUPER_CHAT = "SUPER_CHAT"
    SUPER_STICKER = "SUPER_STICKER"
    MEMBERSHIP = "MEMBERSHIP"
    GIFT = "GIFT"
    SYSTEM = "SYSTEM"


RENDERER_TYPES = {
    "liveChatTextMessageRenderer": MessageType.TEXT,
    "liveChatPaidMessageRenderer": MessageType.SUPER_CHAT,
    "liveChatPaidStickerRenderer": MessageType.SUPER_STICKER,
    "liveChatMembershipItemRenderer": MessageType.MEMBERSHIP,
    "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer": MessageType.GIFT,
    "liveChatSponsorshipsGiftRedemptionAnnouncementRenderer": MessageType.GIFT,
    "liveChatViewerEngagementMessageRenderer": MessageType.SYSTEM,
}

# longest prefixes first so that "NT$" wins over "$"
CURRENCY_SYMBOLS = [
    ("NT$", "TWD"),
    ("HK$", "HKD"),
    ("CA$", "CAD"),
    ("MX$", "MXN"),
    ("R$", "BRL"),
    ("A$", "AUD"),
    ("NZ$", "NZD"),
    ("SGD", "SGD"),
    ("¥", "JPY"),
    ("￥", "JPY"),
    ("$", "USD"),
    ("€", "EUR"),
    ("£", "GBP"),
    ("₩", "KRW"),
    ("₱", "PHP"),
    ("₹", "INR"),
]
AMOUNT_PATTERN = re.compile(r"([0-9][0-9,]*(?:\.[0-9]+)?)")
YEARS_PATTERN = re.compile(r"(\d+)\s*(?:年|years?)", re.I)
MONTHS_PATTERN = re.compile(r"(\d+)\s*(?:か月|ヶ月|カ月|months?)", re.I)
HANDLE_PATTERN = re.compile(r"@\S+")


@dataclass(frozen=True)
class ParsedMessage:
    """One chat item before text features and pseudonymization."""

    message_id: str
    video_offset_ms: int
    posted_at: datetime | None
    author_channel_id: str | None
    message_type: MessageType
    text: str
    emoji_ids: tuple[str, ...] = ()
    amount_micros: int | None = None
    currency: str | None = None
    is_member: bool = False
    member_months: int | None = None
    is_moderator: bool = False
    is_owner: bool = False
    is_verified: bool = False


def render_runs(message: dict[str, Any] | None) -> tuple[str, list[str]]:
    """Returns (plain text with emoji as :shortcode:, emoji IDs) of a message object with runs or simpleText."""
    if not message:
        return "", []
    if "simpleText" in message:
        return str(message["simpleText"]), []
    parts: list[str] = []
    emoji_ids: list[str] = []
    for run in message.get("runs", []):
        if "text" in run:
            parts.append(run["text"])
        elif "emoji" in run:
            emoji = run["emoji"]
            emoji_ids.append(str(emoji.get("emojiId", "")))
            shortcuts = emoji.get("shortcuts") or []
            parts.append(shortcuts[0] if shortcuts else f":{emoji.get('emojiId', 'emoji')}:")
    return "".join(parts), emoji_ids


def parse_amount(text: str) -> tuple[int | None, str | None]:
    """Parses a purchase amount such as "¥1,000" or "NT$75.00" into (micros, ISO currency or the raw symbol)."""
    match = AMOUNT_PATTERN.search(text)
    if match is None:
        return None, None
    value = float(match.group(1).replace(",", ""))
    prefix = text[: match.start()].strip()
    currency = next((code for symbol, code in CURRENCY_SYMBOLS if prefix.startswith(symbol)), prefix or text[match.end() :].strip() or None)
    return round(value * 1_000_000), currency


def parse_member_months(tooltip: str) -> int:
    """Parses the membership length from a badge tooltip ("メンバー（1 年 2 か月）", "Member (6 months)", "New member")."""
    years = YEARS_PATTERN.search(tooltip)
    months = MONTHS_PATTERN.search(tooltip)
    return (int(years.group(1)) * 12 if years else 0) + (int(months.group(1)) if months else 0)


def _parse_badges(renderer: dict[str, Any]) -> dict[str, Any]:
    """Reads moderator, owner, verified and member badges."""
    flags: dict[str, Any] = {"is_member": False, "member_months": None, "is_moderator": False, "is_owner": False, "is_verified": False}
    for badge in renderer.get("authorBadges", []):
        badge_renderer = badge.get("liveChatAuthorBadgeRenderer", {})
        icon = badge_renderer.get("icon", {}).get("iconType")
        if icon == "MODERATOR":
            flags["is_moderator"] = True
        elif icon == "OWNER":
            flags["is_owner"] = True
        elif icon in ("VERIFIED", "CHECK_CIRCLE_THICK"):
            flags["is_verified"] = True
        elif "customThumbnail" in badge_renderer:
            flags["is_member"] = True
            flags["member_months"] = parse_member_months(str(badge_renderer.get("tooltip", "")))
    return flags


def _parse_renderer(name: str, renderer: dict[str, Any], offset_ms: int) -> ParsedMessage | None:
    """Maps one renderer to a message, or None for renderers that carry no message."""
    message_type = RENDERER_TYPES.get(name)
    if message_type is None or "id" not in renderer:
        return None
    text, emoji_ids = render_runs(renderer.get("message"))
    amount: tuple[int | None, str | None] = (None, None)
    if message_type in (MessageType.SUPER_CHAT, MessageType.SUPER_STICKER):
        amount = parse_amount(render_runs(renderer.get("purchaseAmountText"))[0])
    elif message_type is MessageType.MEMBERSHIP and not text:
        text = render_runs(renderer.get("headerSubtext"))[0]
    elif name == "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer":
        header = renderer.get("header", {}).get("liveChatSponsorshipsHeaderRenderer", {})
        text = render_runs(header.get("primaryText"))[0]
        renderer = {**header, **renderer}
    if message_type is MessageType.GIFT:
        # system texts name the gifter's handle, which would identify another viewer
        text = HANDLE_PATTERN.sub("@user", text)
    timestamp = renderer.get("timestampUsec")
    return ParsedMessage(
        message_id=str(renderer["id"]),
        video_offset_ms=offset_ms,
        posted_at=datetime.fromtimestamp(int(timestamp) / 1_000_000, tz=UTC) if timestamp else None,
        author_channel_id=renderer.get("authorExternalChannelId"),
        message_type=message_type,
        text=text,
        emoji_ids=tuple(emoji_ids),
        amount_micros=amount[0],
        currency=amount[1],
        **_parse_badges(renderer),
    )


def parse_replay_line(line: dict[str, Any]) -> Iterator[ParsedMessage]:
    """Yields the messages of one live_chat line; placeholders, tickers and other actions are skipped."""
    action = line.get("replayChatItemAction")
    if not action:
        return
    offset_ms = int(action.get("videoOffsetTimeMsec", 0))
    for item_action in action.get("actions", []):
        item = item_action.get("addChatItemAction", {}).get("item", {})
        for name, renderer in item.items():
            message = _parse_renderer(name, renderer, offset_ms)
            if message is not None:
                yield message
