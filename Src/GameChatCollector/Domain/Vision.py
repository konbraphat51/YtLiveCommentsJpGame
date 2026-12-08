"""Records of the vision stages: bins, frame requests, frame judgments and the run policy (Docs/SystemDesign.md section 5.4)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# answers that are not a candidate game
NON_GAME_ANSWER = "NON_GAME"
OTHER_GAME_ANSWER = "OTHER_GAME"
# stored when the model returned a response that could not be parsed (it is billed, so it is never retried)
ERROR_ANSWER = "ERROR"


class RunPolicy(StrEnum):
    """Which videos the vision stages process."""

    ALWAYS = "always"
    NO_CHAPTERS = "no_chapters"


class FrameScene(StrEnum):
    """What the model says the frame shows."""

    GAMEPLAY = "gameplay"
    MENU_OR_LOADING = "menu_or_loading"
    TALKING_OR_WAITING = "talking_or_waiting"
    OTHER = "other"


@dataclass(frozen=True)
class VisionBin:
    """A time bin [start_ms, end_ms) of a video."""

    index: int
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class VisionCandidate:
    """A game the model may answer with."""

    game_id: str
    title: str


@dataclass(frozen=True)
class VisionRequest:
    """One frame to classify together with its context."""

    video_id: str
    offset_ms: int
    video_title: str
    candidates: tuple[VisionCandidate, ...]

    @property
    def custom_id(self) -> str:
        """Identifier that ties a Batch API result back to its frame."""
        return f"{self.video_id}|{self.offset_ms}"


@dataclass(frozen=True)
class RawAnswer:
    """The parsed model output of one frame: a candidate letter or NON_GAME/OTHER_GAME, plus token usage."""

    answer: str
    scene: str
    confidence: float
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class FrameJudgment:
    """A stored judgment; game_id is a candidate's game ID, NON_GAME, OTHER_GAME or ERROR."""

    video_id: str
    offset_ms: int
    model: str
    prompt_version: str
    game_id: str
    scene: str
    confidence: float
    input_tokens: int
    output_tokens: int
    cost_usd: float
    is_batch: bool
