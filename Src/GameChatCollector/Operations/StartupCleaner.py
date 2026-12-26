"""Removes what an abrupt shutdown leaves behind: unfinished files under Data/ and stale chat download folders."""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from GameChatCollector.Stages.ChatCollector import SCRATCH_DIR_NAME, SCRATCH_PREFIX
from GameChatCollector.Storage.AtomicFile import PARTIAL_MARKER

# Scratch folders younger than this may belong to a CLI command running right now
STALE_SECONDS = 6 * 3600
# File timestamps can lag the clock slightly, so files this close to the start are kept
CLOCK_MARGIN_SECONDS = 5


@dataclass(frozen=True)
class CleanupReport:
    """What was removed."""

    partial_files: int
    clips: int
    scratch_dirs: int


class StartupCleaner:
    """Run once per daemon start; safe to run while the stages work, because only older files are deleted."""

    def __init__(self, data_dir: Path, temp_dir: Path | None = None, now: float | None = None) -> None:
        """Creates the cleaner.

        Args:
            data_dir: The Data/ folder.
            temp_dir: The system temp directory (default: tempfile.gettempdir()).
            now: Daemon start in epoch seconds (default: the current time).
        """
        self._data_dir = data_dir
        self._temp_dir = temp_dir or Path(tempfile.gettempdir())
        self._started_at = now if now is not None else time.time()

    def clean(self) -> CleanupReport:
        """Deletes unfinished files and frame clips from before the start under Data/ and stale chat scratch folders."""
        partial = self._delete_files(self._data_dir.rglob(f"*{PARTIAL_MARKER}.*"))
        clips = self._delete_files((self._data_dir / "Frames").glob("*/*.clip.*"))
        scratch = 0
        # Data/Scratch is where the collector stages downloads; the system temp folder held them before
        for root in (self._data_dir / SCRATCH_DIR_NAME, self._temp_dir):
            for folder in root.glob(f"{SCRATCH_PREFIX}*"):
                if folder.is_dir() and self._started_at - folder.stat().st_mtime > STALE_SECONDS:
                    shutil.rmtree(folder, ignore_errors=True)
                    scratch += 1
        return CleanupReport(partial, clips, scratch)

    def _delete_files(self, paths: Iterable[Path]) -> int:
        """Deletes the regular files among paths that predate the start and returns how many."""
        cutoff = self._started_at - CLOCK_MARGIN_SECONDS
        count = 0
        for path in paths:
            try:
                status = path.stat()
                # yt-dlp may backdate the modification time, so the creation time counts too
                if path.is_file() and max(status.st_mtime, status.st_ctime) < cutoff:
                    path.unlink()
                    count += 1
            except OSError:
                # a running stage renamed or holds the file
                continue
        return count
