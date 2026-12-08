"""Crash-safe file writes: data goes to a temporary sibling that is renamed onto the target only when complete."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Marks unfinished files; StartupCleaner removes the ones a crash left behind
PARTIAL_MARKER = ".partial"


def partial_path(target: Path) -> Path:
    """Returns the temporary sibling of target, keeping its extension (tools such as ffmpeg pick the format from it)."""
    return target.with_name(f"{target.stem}{PARTIAL_MARKER}{target.suffix}")


@contextmanager
def replace_on_success(target: Path) -> Iterator[Path]:
    """Yields a temporary path to write; it replaces target only if the block finishes, so target is never half-written."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = partial_path(target)
    try:
        yield temporary
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
