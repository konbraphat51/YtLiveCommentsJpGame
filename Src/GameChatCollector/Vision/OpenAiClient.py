"""Thin httpx client of the OpenAI endpoints the vision stages use: Responses, Files and Batches."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

BASE_URL = "https://api.openai.com"
RETRY_STATUSES = (429, 500, 502, 503, 504)
MAX_ATTEMPTS = 4


class OpenAiError(RuntimeError):
    """The API refused a request after retries."""


class OpenAiClient:
    """Calls the OpenAI REST API; an httpx.Client can be injected (tests use httpx.MockTransport)."""

    def __init__(self, client: httpx.Client, sleep: Callable[[float], None] = time.sleep) -> None:
        """Creates the client; client must have base_url and the Authorization header set."""
        self._client = client
        self._sleep = sleep

    @classmethod
    def create(cls, api_key: str) -> OpenAiClient:
        """Creates a client for the real API."""
        return cls(httpx.Client(base_url=BASE_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=120))

    def create_response(self, body: dict[str, Any]) -> dict[str, Any]:
        """Calls /v1/responses once (synchronously) and returns the JSON body."""
        return self._request("POST", "/v1/responses", json=body).json()  # type: ignore[no-any-return]

    def upload_batch_file(self, content: bytes) -> str:
        """Uploads a JSONL file for the Batch API and returns its file ID."""
        response = self._request("POST", "/v1/files", data={"purpose": "batch"}, files={"file": ("Requests.jsonl", content, "application/jsonl")})
        return str(response.json()["id"])

    def create_batch(self, file_id: str) -> str:
        """Creates a batch on /v1/responses with a 24 hour window and returns its ID."""
        response = self._request("POST", "/v1/batches", json={"input_file_id": file_id, "endpoint": "/v1/responses", "completion_window": "24h"})
        return str(response.json()["id"])

    def get_batch(self, batch_id: str) -> dict[str, Any]:
        """Returns the batch object (status, output_file_id, error_file_id, request_counts)."""
        return self._request("GET", f"/v1/batches/{batch_id}").json()  # type: ignore[no-any-return]

    def download_file(self, file_id: str) -> str:
        """Returns the text of a file such as a batch output."""
        return self._request("GET", f"/v1/files/{file_id}/content").text

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Sends a request, retrying rate limits and server errors with exponential backoff."""
        for attempt in range(MAX_ATTEMPTS):
            response = self._client.request(method, path, **kwargs)
            if response.status_code in RETRY_STATUSES and attempt + 1 < MAX_ATTEMPTS:
                self._sleep(2**attempt * 5)
                continue
            if response.status_code >= 400:
                raise OpenAiError(f"{method} {path} failed with {response.status_code}: {response.text[:300]}")
            return response
        raise OpenAiError(f"{method} {path} failed")
