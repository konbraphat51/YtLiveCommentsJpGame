"""SQLite tables of the vision stages: frames, judgments, pending batch requests and spend per day."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path

from GameChatCollector.Domain.Vision import FrameJudgment, VisionCandidate
from GameChatCollector.Storage.CatalogConnection import open_catalog

SCHEMA = """
CREATE TABLE IF NOT EXISTS frames (
  video_id TEXT NOT NULL,
  offset_ms INTEGER NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (video_id, offset_ms)
);
CREATE TABLE IF NOT EXISTS vision_judgments (
  video_id TEXT NOT NULL,
  offset_ms INTEGER NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  game_id TEXT NOT NULL,
  scene TEXT NOT NULL,
  confidence REAL NOT NULL,
  input_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  cost_usd REAL NOT NULL,
  is_batch INTEGER NOT NULL,
  PRIMARY KEY (video_id, offset_ms, model, prompt_version)
);
CREATE TABLE IF NOT EXISTS vision_batches (
  batch_id TEXT PRIMARY KEY,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  status TEXT NOT NULL,
  estimated_usd REAL NOT NULL,
  spend_day TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vision_requests (
  video_id TEXT NOT NULL,
  offset_ms INTEGER NOT NULL,
  batch_id TEXT NOT NULL,
  candidates TEXT NOT NULL,
  PRIMARY KEY (video_id, offset_ms, batch_id)
);
CREATE TABLE IF NOT EXISTS vision_spend (
  day TEXT PRIMARY KEY,
  usd REAL NOT NULL
);
"""

OPEN_STATUS = "OPEN"

# WHERE clause on frames f: extracted, not judged with (model, prompt_version) and not in a batch with the given open status
UNJUDGED_FRAME_CONDITION = """f.status = 'OK'
AND NOT EXISTS (SELECT 1 FROM vision_judgments j WHERE j.video_id = f.video_id AND j.offset_ms = f.offset_ms AND j.model = ? AND j.prompt_version = ?)
AND NOT EXISTS (SELECT 1 FROM vision_requests r JOIN vision_batches b ON b.batch_id = r.batch_id WHERE r.video_id = f.video_id AND r.offset_ms = f.offset_ms AND b.status = ?)"""


class VisionRepository:
    """All SQL of the frame and vision stages lives here."""

    def __init__(self, path: Path) -> None:
        """Opens (and creates if needed) the vision tables."""
        self._connection = open_catalog(path)
        self._connection.executescript(SCHEMA)

    def close(self) -> None:
        """Closes the connection."""
        self._connection.close()

    # --- frames ---

    def save_frame(self, video_id: str, offset_ms: int, is_ok: bool, created_at: datetime) -> None:
        """Records that a frame was extracted (OK) or could not be (FAILED)."""
        with self._connection:
            self._connection.execute("INSERT OR REPLACE INTO frames VALUES (?, ?, ?, ?)", (video_id, offset_ms, "OK" if is_ok else "FAILED", created_at.isoformat()))

    def list_frame_offsets(self, video_id: str, only_ok: bool = False) -> set[int]:
        """Returns the offsets that were attempted (or only the extracted ones) for a video."""
        query = "SELECT offset_ms FROM frames WHERE video_id = ?" + (" AND status = 'OK'" if only_ok else "")
        return {row["offset_ms"] for row in self._connection.execute(query, (video_id,))}

    def list_videos_with_frames(self) -> list[str]:
        """Returns video IDs that have at least one extracted frame."""
        return [row["video_id"] for row in self._connection.execute("SELECT DISTINCT video_id FROM frames WHERE status = 'OK' ORDER BY video_id")]

    # --- judgments ---

    def save_judgments(self, judgments: Iterable[FrameJudgment]) -> None:
        """Stores judgments; an existing one with the same key is kept."""
        with self._connection:
            self._connection.executemany(
                "INSERT OR IGNORE INTO vision_judgments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(j.video_id, j.offset_ms, j.model, j.prompt_version, j.game_id, j.scene, j.confidence, j.input_tokens, j.output_tokens, j.cost_usd, int(j.is_batch)) for j in judgments],
            )

    def list_judgments(self, video_id: str, model: str, prompt_version: str) -> list[FrameJudgment]:
        """Returns the judgments of a video made with a model and prompt version, in time order."""
        rows = self._connection.execute("SELECT * FROM vision_judgments WHERE video_id = ? AND model = ? AND prompt_version = ? ORDER BY offset_ms", (video_id, model, prompt_version))
        return [FrameJudgment(r["video_id"], r["offset_ms"], r["model"], r["prompt_version"], r["game_id"], r["scene"], r["confidence"], r["input_tokens"], r["output_tokens"], r["cost_usd"], bool(r["is_batch"])) for r in rows]

    def list_judged_offsets(self, video_id: str, model: str, prompt_version: str) -> set[int]:
        """Returns the offsets already judged with a model and prompt version."""
        rows = self._connection.execute("SELECT offset_ms FROM vision_judgments WHERE video_id = ? AND model = ? AND prompt_version = ?", (video_id, model, prompt_version))
        return {row["offset_ms"] for row in rows}

    # --- batches ---

    def add_batch(self, batch_id: str, model: str, prompt_version: str, estimated_usd: float, spend_day: date, created_at: datetime, requests: Iterable[tuple[str, int, tuple[VisionCandidate, ...]]]) -> None:
        """Records a submitted batch with the requests it contains (video_id, offset_ms, candidates)."""
        with self._connection:
            self._connection.execute("INSERT INTO vision_batches VALUES (?, ?, ?, ?, ?, ?, ?)", (batch_id, model, prompt_version, OPEN_STATUS, estimated_usd, spend_day.isoformat(), created_at.isoformat()))
            self._connection.executemany(
                "INSERT INTO vision_requests VALUES (?, ?, ?, ?)",
                [(video_id, offset_ms, batch_id, json.dumps([[c.game_id, c.title] for c in candidates], ensure_ascii=False)) for video_id, offset_ms, candidates in requests],
            )

    def list_open_batches(self) -> list[tuple[str, str, str, float, date]]:
        """Returns (batch_id, model, prompt_version, estimated_usd, spend_day) of batches whose results are not imported yet."""
        rows = self._connection.execute("SELECT * FROM vision_batches WHERE status = ? ORDER BY created_at", (OPEN_STATUS,))
        return [(r["batch_id"], r["model"], r["prompt_version"], r["estimated_usd"], date.fromisoformat(r["spend_day"])) for r in rows]

    def list_batch_requests(self, batch_id: str) -> dict[str, tuple[VisionCandidate, ...]]:
        """Returns the candidates of each request of a batch, keyed by custom ID (video_id|offset_ms)."""
        rows = self._connection.execute("SELECT * FROM vision_requests WHERE batch_id = ?", (batch_id,))
        return {f"{r['video_id']}|{r['offset_ms']}": tuple(VisionCandidate(g, t) for g, t in json.loads(r["candidates"])) for r in rows}

    def count_unjudged_frames(self, model: str, prompt_version: str) -> int:
        """Returns extracted frames that have no judgment for a model and prompt version and are not in an open batch."""
        row = self._connection.execute(f"SELECT COUNT(*) AS n FROM frames f WHERE {UNJUDGED_FRAME_CONDITION}", (model, prompt_version, OPEN_STATUS)).fetchone()
        return int(row["n"])

    def list_videos_with_unjudged_frames(self, model: str, prompt_version: str) -> set[str]:
        """Returns video IDs that have extracted frames with no judgment for a model and prompt version and not in an open batch."""
        rows = self._connection.execute(f"SELECT DISTINCT f.video_id FROM frames f WHERE {UNJUDGED_FRAME_CONDITION}", (model, prompt_version, OPEN_STATUS))
        return {row["video_id"] for row in rows}

    def list_pending_offsets(self, video_id: str) -> set[int]:
        """Returns the offsets of a video that sit in an open batch."""
        rows = self._connection.execute(
            "SELECT r.offset_ms FROM vision_requests r JOIN vision_batches b ON b.batch_id = r.batch_id WHERE r.video_id = ? AND b.status = ?",
            (video_id, OPEN_STATUS),
        )
        return {row["offset_ms"] for row in rows}

    def close_batch(self, batch_id: str, status: str) -> None:
        """Marks a batch as imported or failed and drops its pending requests."""
        with self._connection:
            self._connection.execute("UPDATE vision_batches SET status = ? WHERE batch_id = ?", (status, batch_id))
            self._connection.execute("DELETE FROM vision_requests WHERE batch_id = ?", (batch_id,))

    # --- spend ---

    def add_spend(self, day: date, usd: float) -> None:
        """Adds estimated USD (negative to release a reservation) to a day."""
        with self._connection:
            self._connection.execute("INSERT INTO vision_spend VALUES (?, ?) ON CONFLICT (day) DO UPDATE SET usd = usd + excluded.usd", (day.isoformat(), usd))

    def get_spend(self, day: date) -> float:
        """Returns the estimated USD spent on a day."""
        row = self._connection.execute("SELECT usd FROM vision_spend WHERE day = ?", (day.isoformat(),)).fetchone()
        return float(row["usd"]) if row else 0.0

    def get_total_spend(self) -> float:
        """Returns the estimated USD spent over all days."""
        row = self._connection.execute("SELECT COALESCE(SUM(usd), 0) AS total FROM vision_spend").fetchone()
        return float(row["total"])
