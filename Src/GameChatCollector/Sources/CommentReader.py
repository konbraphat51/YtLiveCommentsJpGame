"""Reads every comment posted under a video (threads and their replies) through the Data API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Sources.YouTubeApiClient import VideoNotFoundError, YouTubeApiClient

PAGE_SIZE = 100
THREADS_METHOD = "commentThreads.list"
REPLIES_METHOD = "comments.list"


@dataclass(frozen=True)
class CommentReadResult:
    """Every response needed for the comments of one video, in request order."""

    # each page is {"method", "params", "response"}, so the archived file explains itself
    pages: list[dict[str, Any]]
    # the call limit was reached before all comments were read
    is_truncated: bool


class CommentReader:
    """Pages through the threads of a video and completes threads whose replies are not all inlined."""

    def __init__(self, client: YouTubeApiClient, lane: Lane, max_calls: int) -> None:
        """Creates a reader.

        Args:
            client: Data API client.
            lane: Lane charged for every page.
            max_calls: Upper bound of API calls per video.
        """
        self._client = client
        self._lane = lane
        self._max_calls = max_calls

    def read(self, video_id: str) -> CommentReadResult:
        """Reads the thread pages, newest thread first, then the replies that are still missing."""
        pages: list[dict[str, Any]] = []
        is_complete = self._read_all(pages, THREADS_METHOD, {"part": "snippet,replies", "videoId": video_id, "order": "time"})
        threads = [item for page in pages for item in page["response"].get("items", [])]
        for thread in threads:
            # a thread carries only a few of its replies
            if thread["snippet"].get("totalReplyCount", 0) > len(thread.get("replies", {}).get("comments", [])):
                try:
                    is_complete = self._read_all(pages, REPLIES_METHOD, {"part": "snippet", "parentId": thread["id"]}) and is_complete
                except VideoNotFoundError:
                    # the thread was deleted after its page was read
                    continue
        return CommentReadResult(pages, is_truncated=not is_complete)

    def _read_all(self, pages: list[dict[str, Any]], method: str, query: dict[str, Any]) -> bool:
        """Appends pages until the last one; returns False if the call limit stopped it."""
        params = {**query, "maxResults": PAGE_SIZE, "textFormat": "plainText"}
        while len(pages) < self._max_calls:
            response = self._client.call_comments(method, self._lane, params)
            pages.append({"method": method, "params": params, "response": response})
            token = response.get("nextPageToken")
            if not token:
                return True
            params = {**params, "pageToken": token}
        return False
