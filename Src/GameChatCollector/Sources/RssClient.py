"""Reads a channel's public RSS feed (about the latest 15 uploads) without spending Data API quota."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import httpx
from defusedxml import ElementTree

from GameChatCollector.Domain.Channel import parse_api_datetime
from GameChatCollector.Operations.RateLimiter import RateLimiter

FEED_URL = "https://www.youtube.com/feeds/videos.xml"
NAMESPACES = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}


@dataclass(frozen=True)
class FeedEntry:
    """One upload listed in a feed."""

    video_id: str
    title: str
    published_at: datetime | None


def parse_feed(xml_text: str) -> list[FeedEntry]:
    """Parses an Atom feed returned by FEED_URL."""
    root = ElementTree.fromstring(xml_text)
    entries: list[FeedEntry] = []
    for entry in root.findall("atom:entry", NAMESPACES):
        video_id = entry.findtext("yt:videoId", default="", namespaces=NAMESPACES)
        if video_id:
            entries.append(FeedEntry(video_id, entry.findtext("atom:title", default="", namespaces=NAMESPACES), parse_api_datetime(entry.findtext("atom:published", namespaces=NAMESPACES))))
    return entries


class RssClient:
    """Fetches feeds politely through a shared rate limiter."""

    def __init__(self, limiter: RateLimiter, http: httpx.Client | None = None) -> None:
        """Creates a client.

        Args:
            limiter: Shared limiter for YouTube web endpoints.
            http: Optional HTTP client (for tests).
        """
        self._limiter = limiter
        self._http = http or httpx.Client(timeout=30.0)

    def fetch_entries(self, channel_id: str) -> list[FeedEntry]:
        """Returns the entries of one channel's feed; a missing feed (404) gives an empty list."""
        self._limiter.wait()
        response = self._http.get(FEED_URL, params={"channel_id": channel_id})
        if response.status_code == 404:
            return []
        response.raise_for_status()
        return parse_feed(response.text)
