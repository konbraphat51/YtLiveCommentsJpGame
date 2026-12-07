"""Reads chat-replay availability and the game card from a video's watch page (ytInitialData); checked against live pages on 2026-12-07."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from GameChatCollector.Operations.RateLimiter import RateLimiter

INITIAL_DATA_PATTERN = re.compile(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", re.S)
WATCH_URL = "https://www.youtube.com/watch"


class WatchPageBlockedError(RuntimeError):
    """Raised when YouTube answers with its bot-check page; the caller must stop instead of retrying."""


@dataclass(frozen=True)
class WatchPageFacts:
    """What the policy needs from one watch page."""

    video_id: str
    is_chat_replay_available: bool
    game_card_title: str | None
    game_card_browse_id: str | None


def iterate_dicts(node: Any) -> Iterator[dict[str, Any]]:
    """Yields every dict nested in a JSON value (depth-first)."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from iterate_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from iterate_dicts(value)


def find_attribute_game_card(engagement_panels: Any) -> tuple[str | None, str | None]:
    """Returns (title, browse_id) of the game in the description's attribute section (layout seen 2026-12), or (None, None)."""
    for node in iterate_dicts(engagement_panels):
        section = node.get("videoAttributesSectionViewModel")
        # the gaming section is told apart from music and others by its language-independent footer icon
        if not isinstance(section, dict) or section.get("footerButton", {}).get("buttonViewModel", {}).get("iconName") != "GAMING_LOGO":
            continue
        for item in section.get("videoAttributeViewModels", []):
            attribute = item.get("videoAttributeViewModel", {})
            if attribute.get("title"):
                return attribute["title"], attribute.get("onTap", {}).get("innertubeCommand", {}).get("browseEndpoint", {}).get("browseId")
    return None, None


def find_legacy_game_card(results: Any) -> tuple[str | None, str | None]:
    """Returns (title, browse_id) of the older box-art richMetadataRenderer, or (None, None)."""
    for node in iterate_dicts(results):
        renderer = node.get("richMetadataRenderer")
        if isinstance(renderer, dict) and renderer.get("style") == "RICH_METADATA_RENDERER_STYLE_BOX_ART":
            title = renderer.get("title", {}).get("simpleText") or "".join(run.get("text", "") for run in renderer.get("title", {}).get("runs", []))
            return title or None, renderer.get("endpoint", {}).get("browseEndpoint", {}).get("browseId")
    return None, None


def parse_watch_facts(video_id: str, initial_data: dict[str, Any]) -> WatchPageFacts:
    """Extracts chat replay availability and the game card from ytInitialData.

    Args:
        video_id: The video the page belongs to.
        initial_data: The parsed ytInitialData object.
    """
    results = initial_data.get("contents", {}).get("twoColumnWatchNextResults", {})
    # an archive with chat replay carries a liveChatRenderer; a disabled replay shows a conversationBarRenderer message
    is_available = "liveChatRenderer" in results.get("conversationBar", {})
    title, browse_id = find_attribute_game_card(initial_data.get("engagementPanels", []))
    if title is None:
        title, browse_id = find_legacy_game_card(results)
    return WatchPageFacts(video_id, is_available, title, browse_id)


class WatchPageScraper:
    """Fetches watch pages politely (one request per interval, with jitter) and parses them."""

    def __init__(self, limiter: RateLimiter | None = None, http: httpx.Client | None = None) -> None:
        """Creates a scraper.

        Args:
            limiter: Shared limiter for YouTube web endpoints (default: one request per second).
            http: Optional HTTP client (for tests).
        """
        self._limiter = limiter or RateLimiter()
        self._http = http or httpx.Client(timeout=30.0, follow_redirects=False, headers={"Accept-Language": "ja,en;q=0.8", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"})

    def fetch_facts(self, video_id: str) -> WatchPageFacts:
        """Fetches and parses one watch page; raises WatchPageBlockedError on a bot check."""
        return parse_watch_facts(video_id, self.fetch_initial_data(video_id))

    def fetch_initial_data(self, video_id: str) -> dict[str, Any]:
        """Fetches one watch page and returns its ytInitialData; raises WatchPageBlockedError on a bot check."""
        self._limiter.wait()
        response = self._http.get(WATCH_URL, params={"v": video_id, "hl": "ja", "gl": "JP"})
        if response.is_redirect or response.status_code == 429:
            raise WatchPageBlockedError(f"watch page blocked (HTTP {response.status_code}); run from a network where watch pages load")
        response.raise_for_status()
        match = INITIAL_DATA_PATTERN.search(response.text)
        if match is None:
            raise ValueError(f"ytInitialData not found for {video_id}")
        data: dict[str, Any] = json.loads(match.group(1))
        return data
