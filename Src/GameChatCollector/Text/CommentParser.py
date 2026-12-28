"""Parses Data API comment responses into comments without display names or handles added by YouTube."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from GameChatCollector.Domain.Channel import parse_api_datetime

# YouTube puts the handle of the answered viewer at the start of a reply
REPLY_HANDLE_PATTERN = re.compile(r"^[\s\u200b]*@\S+")


@dataclass(frozen=True)
class ParsedComment:
    """One top-level comment or reply."""

    comment_id: str
    # the top-level comment a reply belongs to, None for a top-level comment
    parent_id: str | None
    author_channel_id: str | None
    text: str
    like_count: int
    # number of replies YouTube reports, None for a reply
    reply_count: int | None
    posted_at: datetime | None
    updated_at: datetime | None


def parse_comment_page(response: dict[str, Any]) -> Iterator[ParsedComment]:
    """Yields the comments of one commentThreads.list or comments.list response."""
    for item in response.get("items", []):
        if item.get("kind") == "youtube#commentThread":
            thread = item["snippet"]
            yield _parse_comment(thread["topLevelComment"], None, thread.get("totalReplyCount", 0))
            for reply in item.get("replies", {}).get("comments", []):
                yield _parse_comment(reply, item["id"], None)
        else:
            yield _parse_comment(item, item["snippet"].get("parentId") or item["id"].split(".")[0], None)


def _parse_comment(comment: dict[str, Any], parent_id: str | None, reply_count: int | None) -> ParsedComment:
    """Maps one comment resource."""
    snippet = comment["snippet"]
    text = snippet.get("textDisplay", "")
    return ParsedComment(
        comment_id=comment["id"],
        parent_id=parent_id,
        author_channel_id=snippet.get("authorChannelId", {}).get("value"),
        text=REPLY_HANDLE_PATTERN.sub("@user", text) if parent_id else text,
        like_count=int(snippet.get("likeCount", 0)),
        reply_count=reply_count,
        posted_at=parse_api_datetime(snippet.get("publishedAt")),
        updated_at=parse_api_datetime(snippet.get("updatedAt")),
    )
