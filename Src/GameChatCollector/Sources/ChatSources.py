"""Chat sources: the ChatSource interface and the yt-dlp replay downloader (live_chat track)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

WATCH_URL = "https://www.youtube.com/watch?v={video_id}"


class ChatUnavailableError(RuntimeError):
    """Raised when a video has no downloadable chat (private, members-only, removed or replay disabled)."""


class ChatSource(Protocol):
    """Downloads the raw chat of one video as JSON lines."""

    def download(self, video_id: str, work_dir: Path) -> Path:
        """Writes the chat into work_dir and returns the file; raises ChatUnavailableError if there is none."""
        ...


class ReplayChatSource:
    """Reads the chat replay of a finished stream through yt-dlp; each line is one replayChatItemAction."""

    def download(self, video_id: str, work_dir: Path) -> Path:
        """Downloads the live_chat subtitle track of a video.

        Args:
            video_id: The video.
            work_dir: Scratch directory for yt-dlp's output.
        """
        work_dir.mkdir(parents=True, exist_ok=True)
        options = {
            "skip_download": True,
            "writesubtitles": True,
            "subtitleslangs": ["live_chat"],
            "outtmpl": str(work_dir / "%(id)s.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
        }
        try:
            with YoutubeDL(options) as downloader:
                downloader.download([WATCH_URL.format(video_id=video_id)])
        except DownloadError as error:
            raise ChatUnavailableError(str(error)) from error
        path = work_dir / f"{video_id}.live_chat.json"
        if not path.exists():
            raise ChatUnavailableError("no live_chat track")
        return path
