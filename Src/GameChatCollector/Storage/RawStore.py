"""Immutable store of raw responses (API, watch pages, chat) as gzipped files under Data/Raw/."""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from GameChatCollector.Storage.AtomicFile import replace_on_success


class RawStore:
    """Writes each response once to Raw/{kind}/{YYYY-MM-DD}/{timestamp}_{digest}.json.gz and never modifies it."""

    def __init__(self, root: Path) -> None:
        """Creates a store rooted at Data/Raw."""
        self._root = root

    def to_key(self, path: Path) -> str:
        """Returns the catalog key of a stored file: its POSIX path relative to the root, so the data folder can move."""
        return path.relative_to(self._root).as_posix()

    def resolve(self, key: str) -> Path:
        """Returns the file of a catalog key (an absolute key, as tests use, is returned unchanged)."""
        path = Path(key)
        return path if path.is_absolute() else self._root / path

    def put_json(self, kind: str, payload: dict[str, Any], request: dict[str, Any], fetched_at: datetime) -> Path:
        """Stores a response together with the request that produced it.

        Args:
            kind: Category such as "Api/channels.list".
            payload: The response body.
            request: The request parameters, without credentials.
            fetched_at: When the response was received.
        """
        body = json.dumps({"request": request, "fetched_at": fetched_at.isoformat(), "response": payload}, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(body).hexdigest()[:16]
        directory = self._root / kind / fetched_at.date().isoformat()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{fetched_at.strftime('%H%M%S%f')}_{digest}.json.gz"
        if not path.exists():
            with replace_on_success(path) as temporary:
                temporary.write_bytes(gzip.compress(body))
        return path

    def put_json_lines(self, relative_path: str, records: Iterable[dict[str, Any]]) -> tuple[Path, str]:
        """Writes one JSON object per line into Raw/{relative_path}.gz and returns (path, sha256 of the uncompressed bytes).

        Args:
            relative_path: Target such as "Comments/{video_id}/{timestamp}.jsonl".
            records: The objects to store.
        """
        target = self._root / f"{relative_path}.gz"
        body = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
        with replace_on_success(target) as temporary:
            temporary.write_bytes(gzip.compress(body, compresslevel=6))
        return target, hashlib.sha256(body).hexdigest()

    def put_file(self, relative_path: str, source: Path) -> tuple[Path, str]:
        """Gzips a downloaded file into Raw/{relative_path}.gz and returns (path, sha256 of the uncompressed bytes).

        Args:
            relative_path: Target such as "Chat/{video_id}/REPLAY.jsonl".
            source: The downloaded file; it is left in place.
        """
        target = self._root / f"{relative_path}.gz"
        digest = hashlib.sha256()
        with replace_on_success(target) as temporary, source.open("rb") as reader, gzip.open(temporary, "wb", compresslevel=6) as writer:
            while chunk := reader.read(1 << 20):
                digest.update(chunk)
                writer.write(chunk)
        return target, digest.hexdigest()
