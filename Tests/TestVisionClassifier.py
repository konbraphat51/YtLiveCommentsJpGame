"""Tests of the OpenAI vision classifier through httpx.MockTransport (the real API is never called)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from GameChatCollector.Domain.Vision import ERROR_ANSWER, VisionCandidate, VisionRequest
from GameChatCollector.Vision.OpenAiClient import OpenAiClient, OpenAiError
from GameChatCollector.Vision.VisionClassifier import BatchState, OpenAiVisionClassifier
from GameChatCollector.Vision.VisionPrompt import resolve_answer

REQUEST = VisionRequest("v1", 300_000, "【マイクラ】建築", (VisionCandidate("yt:A", "ゲームA"), VisionCandidate("yt:B", "ゲームB")))


def response_body(answer: str = "B", scene: str = "gameplay", tokens: tuple[int, int] = (748, 20)) -> dict[str, object]:
    text = json.dumps({"answer": answer, "scene": scene, "confidence": 0.8})
    return {"output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": text}]}], "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]}}


def build_classifier(handler: httpx.MockTransport, tmp_path: Path) -> OpenAiVisionClassifier:
    http = httpx.Client(transport=handler, base_url="https://api.openai.com", headers={"Authorization": "Bearer test"})
    return OpenAiVisionClassifier(OpenAiClient(http, sleep=lambda _: None), "gpt-5.4-mini", tmp_path, read_image=lambda _: b"jpeg")


def test_sync_request_is_strict_low_detail_without_reasoning(tmp_path: Path) -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/responses" and request.headers["Authorization"] == "Bearer test"
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=response_body())

    answer = build_classifier(httpx.MockTransport(handler), tmp_path).classify(REQUEST)
    body = seen[0]
    assert body["model"] == "gpt-5.4-mini" and body["reasoning"] == {"effort": "none"}
    schema = body["text"]["format"]  # type: ignore[index]
    assert schema["strict"] is True and schema["schema"]["properties"]["answer"]["enum"] == ["A", "B", "NON_GAME", "OTHER_GAME"]
    user = body["input"][1]["content"]  # type: ignore[index]
    assert "A: ゲームA" in user[0]["text"] and user[1]["detail"] == "low" and user[1]["image_url"].startswith("data:image/jpeg;base64,")
    assert (answer.answer, answer.scene, answer.input_tokens, answer.output_tokens) == ("B", "gameplay", 748, 20)
    assert resolve_answer(answer.answer, REQUEST.candidates) == "yt:B" and resolve_answer("NON_GAME", REQUEST.candidates) == "NON_GAME" and resolve_answer("H", REQUEST.candidates) == ERROR_ANSWER


def test_rate_limits_are_retried_and_other_errors_raise(tmp_path: Path) -> None:
    statuses = iter([429, 500, 200])
    classifier = build_classifier(httpx.MockTransport(lambda r: httpx.Response(next(statuses), json=response_body())), tmp_path)
    assert classifier.classify(REQUEST).answer == "B"
    with pytest.raises(OpenAiError):
        build_classifier(httpx.MockTransport(lambda r: httpx.Response(401, json={})), tmp_path).classify(REQUEST)


def test_unparsable_output_becomes_error_answer_with_usage(tmp_path: Path) -> None:
    answer = build_classifier(httpx.MockTransport(lambda r: httpx.Response(200, json={"output": [], "usage": {"input_tokens": 700, "output_tokens": 200}})), tmp_path).classify(REQUEST)
    assert answer.answer == ERROR_ANSWER and answer.input_tokens == 700


def test_batch_is_uploaded_created_polled_and_parsed(tmp_path: Path) -> None:
    uploaded: list[bytes] = []
    created: list[dict[str, object]] = []
    state = {"status": "in_progress"}
    output = json.dumps({"custom_id": "v1|300000", "response": {"status_code": 200, "body": response_body("A")}, "error": None}) + "\n" + json.dumps({"custom_id": "v1|900000", "response": None, "error": {"code": "x"}})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/files" and request.method == "POST":
            uploaded.append(request.content)
            return httpx.Response(200, json={"id": "file-1"})
        if request.url.path == "/v1/batches" and request.method == "POST":
            created.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "batch-1"})
        if request.url.path == "/v1/batches/batch-1":
            return httpx.Response(200, json={"status": state["status"], "output_file_id": "file-2"})
        assert request.url.path == "/v1/files/file-2/content"
        return httpx.Response(200, text=output)

    classifier = build_classifier(httpx.MockTransport(handler), tmp_path)
    assert classifier.submit_batch([REQUEST]) == "batch-1"
    assert created == [{"input_file_id": "file-1", "endpoint": "/v1/responses", "completion_window": "24h"}]
    line = json.loads(uploaded[0].split(b"Requests.jsonl")[1].split(b"\r\n\r\n")[1].split(b"\r\n--")[0])
    assert line["custom_id"] == "v1|300000" and line["url"] == "/v1/responses" and line["method"] == "POST"
    assert classifier.fetch_batch("batch-1").state is BatchState.RUNNING
    state["status"] = "completed"
    outcome = classifier.fetch_batch("batch-1")
    assert outcome.state is BatchState.COMPLETED and list(outcome.answers) == ["v1|300000"] and outcome.answers["v1|300000"].answer == "A"
    state["status"] = "expired"
    assert classifier.fetch_batch("batch-1").state is BatchState.FAILED
