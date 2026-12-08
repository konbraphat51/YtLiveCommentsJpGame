"""Builds Responses API request bodies for one frame and parses the model output (candidate letters, strict JSON schema)."""

from __future__ import annotations

import base64
import json
from typing import Any

from GameChatCollector.Domain.Vision import ERROR_ANSWER, NON_GAME_ANSWER, OTHER_GAME_ANSWER, FrameScene, RawAnswer, VisionCandidate, VisionRequest

# bump when the prompt, schema or image settings change; judgments are cached per (video, offset, model, prompt version)
PROMPT_VERSION = "1"
LETTERS = "ABCDEFGH"
MAX_OUTPUT_TOKENS = 200
SYSTEM_PROMPT = "You label one frame from a Japanese game live stream. Decide which candidate game is being played on screen. " "A game screen counts as the game even if the streamer is only talking over it. " "Answer NON_GAME if the frame shows no game at all (only the streamer or avatar talking, a waiting or ending screen, a desktop). " "Answer OTHER_GAME if a game is clearly being played but it is none of the candidates. Use only what is visible."


def build_body(model: str, request: VisionRequest, image: bytes) -> dict[str, Any]:
    """Returns the /v1/responses body: reasoning off, low image detail and an answer enum limited to the candidates."""
    letters = LETTERS[: len(request.candidates)]
    listing = "\n".join(f"{letter}: {candidate.title}" for letter, candidate in zip(letters, request.candidates, strict=True))
    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string", "enum": [*letters, NON_GAME_ANSWER, OTHER_GAME_ANSWER]},
            "scene": {"type": "string", "enum": [scene.value for scene in FrameScene]},
            "confidence": {"type": "number"},
        },
        "required": ["answer", "scene", "confidence"],
        "additionalProperties": False,
    }
    picture = {"type": "input_image", "image_url": f"data:image/jpeg;base64,{base64.b64encode(image).decode()}", "detail": "low"}
    return {
        "model": model,
        "reasoning": {"effort": "none"},
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "input": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [{"type": "input_text", "text": f"Stream title: {request.video_title}\nCandidates:\n{listing}"}, picture]},
        ],
        "text": {"format": {"type": "json_schema", "name": "frame_label", "strict": True, "schema": schema}},
    }


def parse_payload(payload: dict[str, Any]) -> RawAnswer:
    """Parses a Responses API body; an unreadable output becomes an ERROR answer that keeps the token usage."""
    usage = payload.get("usage") or {}
    input_tokens, output_tokens = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    try:
        text = next(c["text"] for o in payload["output"] if o.get("type") == "message" for c in o["content"] if c.get("type") == "output_text")
        parsed = json.loads(text)
        return RawAnswer(str(parsed["answer"]), str(parsed["scene"]), float(parsed["confidence"]), input_tokens, output_tokens)
    except (KeyError, StopIteration, TypeError, ValueError):
        return RawAnswer(ERROR_ANSWER, FrameScene.OTHER.value, 0.0, input_tokens, output_tokens)


def resolve_answer(answer: str, candidates: tuple[VisionCandidate, ...]) -> str:
    """Maps a candidate letter to its game ID; NON_GAME and OTHER_GAME pass through, anything else is an ERROR."""
    if answer in (NON_GAME_ANSWER, OTHER_GAME_ANSWER):
        return answer
    index = LETTERS.find(answer) if len(answer) == 1 else -1
    return candidates[index].game_id if 0 <= index < len(candidates) else ERROR_ANSWER
