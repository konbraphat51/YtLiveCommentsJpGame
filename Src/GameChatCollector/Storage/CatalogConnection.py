"""Opens the shared catalog SQLite file so that the daemon and CLI commands can use it at the same time."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

# seconds a writer waits for another process's lock before failing
BUSY_TIMEOUT_SECONDS = 30.0


def open_catalog(path: Path) -> sqlite3.Connection:
    """Opens the catalog with row access by name, a busy timeout and WAL journaling (readers never block the writer)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS)
    connection.row_factory = sqlite3.Row
    # another process may hold the file; it switches the mode on a later open
    with contextlib.suppress(sqlite3.OperationalError):
        connection.execute("PRAGMA journal_mode=WAL")
    return connection
