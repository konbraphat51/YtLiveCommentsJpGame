"""Classifies frames: synchronously for small runs, or through the Batch API (half price) for bulk work."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from GameChatCollector.Domain.Vision import RawAnswer, VisionRequest
from GameChatCollector.Vision.FrameSampler import frame_path
from GameChatCollector.Vision.OpenAiClient import OpenAiClient
from GameChatCollector.Vision.VisionPrompt import build_body, parse_payload

# one batch file stays far below the 200 MB limit (a frame is about 80 KB as base64)
MAX_REQUESTS_PER_BATCH = 1000


class BatchState(StrEnum):
    """Where a submitted batch is."""

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class BatchOutcome:
    """The state of a batch and, when completed, the answers by custom ID (requests that errored are absent)."""

    state: BatchState
    answers: dict[str, RawAnswer] = field(default_factory=dict)


class VisionClassifier(ABC):
    """Turns frame requests into answers; the model and the transport are the implementation's business."""

    @abstractmethod
    def classify(self, request: VisionRequest) -> RawAnswer:
        """Classifies one frame synchronously."""

    @abstractmethod
    def submit_batch(self, requests: list[VisionRequest]) -> str:
        """Submits requests as one batch and returns the batch ID."""

    @abstractmethod
    def fetch_batch(self, batch_id: str) -> BatchOutcome:
        """Returns the state of a batch and, once it is completed, its answers."""


class OpenAiVisionClassifier(VisionClassifier):
    """Reads frames from disk and classifies them with an OpenAI vision model."""

    def __init__(self, client: OpenAiClient, model: str, frames_dir: Path, read_image: Callable[[Path], bytes] | None = None) -> None:
        """Creates the classifier; read_image defaults to reading the file."""
        self._client = client
        self._model = model
        self._frames_dir = frames_dir
        self._read_image = read_image or (lambda path: path.read_bytes())

    def classify(self, request: VisionRequest) -> RawAnswer:
        """Calls the Responses API for one frame."""
        return parse_payload(self._client.create_response(self._build_body(request)))

    def submit_batch(self, requests: list[VisionRequest]) -> str:
        """Uploads a JSONL file with one /v1/responses request per frame and creates the batch."""
        lines = [json.dumps({"custom_id": r.custom_id, "method": "POST", "url": "/v1/responses", "body": self._build_body(r)}, ensure_ascii=False) for r in requests]
        return self._client.create_batch(self._client.upload_batch_file("\n".join(lines).encode("utf-8")))

    def fetch_batch(self, batch_id: str) -> BatchOutcome:
        """Polls a batch; completed batches are downloaded and parsed."""
        batch = self._client.get_batch(batch_id)
        status = batch["status"]
        if status in ("failed", "expired", "cancelled"):
            return BatchOutcome(BatchState.FAILED)
        if status != "completed":
            return BatchOutcome(BatchState.RUNNING)
        answers: dict[str, RawAnswer] = {}
        if batch.get("output_file_id"):
            for line in self._client.download_file(batch["output_file_id"]).splitlines():
                record = json.loads(line)
                response = record.get("response") or {}
                if record.get("error") is None and response.get("status_code") == 200:
                    answers[record["custom_id"]] = parse_payload(response["body"])
        return BatchOutcome(BatchState.COMPLETED, answers)

    def _build_body(self, request: VisionRequest) -> dict[str, object]:
        """Builds the request body with the stored frame image."""
        return build_body(self._model, request, self._read_image(frame_path(self._frames_dir, request.video_id, request.offset_ms)))
