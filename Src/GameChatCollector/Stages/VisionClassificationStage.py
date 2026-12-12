"""Stage 7: classifies stored frames with the OpenAI vision model (the only stage that spends money) and imports batch results."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from GameChatCollector.Domain.Vision import FrameJudgment, RawAnswer, VisionCandidate, VisionRequest
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.CandidateBuilder import CandidateBuilder
from GameChatCollector.Vision.CostTracker import CostTracker, to_spend_day
from GameChatCollector.Vision.OpenAiClient import OpenAiError
from GameChatCollector.Vision.VideoSelector import VisionVideoSelector
from GameChatCollector.Vision.VisionClassifier import MAX_REQUESTS_PER_BATCH, BatchState, VisionClassifier
from GameChatCollector.Vision.VisionPrompt import PROMPT_VERSION, resolve_answer

SYNC_WORKERS = 4


@dataclass
class SubmitReport:
    """Result of one submit run."""

    videos: int = 0
    frames: int = 0
    estimated_usd: float = 0.0
    batches: int = 0
    failed: int = 0
    # the next video did not fit into the daily or lifetime budget
    is_budget_exhausted: bool = False


@dataclass
class PollReport:
    """Result of one poll run."""

    imported_batches: int = 0
    judgments: int = 0
    running_batches: int = 0
    failed_batches: int = 0


class VisionClassificationStage:
    """Submits unjudged frames (never over budget) and imports finished batches; judgments are cached per (video, offset, model, prompt)."""

    def __init__(
        self,
        vision: VisionRepository,
        selector: VisionVideoSelector,
        classifier: VisionClassifier,
        build_candidates: Callable[[], CandidateBuilder],
        costs: CostTracker,
        model: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Creates the stage; build_candidates is called once per submit run."""
        self._vision = vision
        self._selector = selector
        self._classifier = classifier
        self._build_candidates = build_candidates
        self._costs = costs
        self._model = model
        self._clock = clock or (lambda: datetime.now(UTC))

    def count_affordable_new_frames(self) -> int:
        """Returns how many more frames the remaining budget can classify, after the frames already waiting for a judgment."""
        per_frame = self._costs.estimate(1, True)
        affordable = int(self._costs.remaining(self._clock()) / per_frame) if per_frame > 0 else 0
        return max(affordable - self._vision.count_unjudged_frames(self._model, PROMPT_VERSION), 0)

    def submit(self, max_videos: int, is_sync: bool) -> SubmitReport:
        """Classifies the frames of up to max_videos videos, synchronously or as Batch API jobs; refuses what would exceed a budget."""
        report = SubmitReport()
        # reading every finished video is slow, so do it only when some frame is waiting
        waiting = self._vision.list_videos_with_unjudged_frames(self._model, PROMPT_VERSION)
        if not waiting:
            return report
        now = self._clock()
        builder = self._build_candidates()
        requests: list[VisionRequest] = []
        for video in (v for v in self._selector.list_eligible() if v.video_id in waiting):
            if report.videos >= max_videos:
                break
            offsets = self._list_unjudged_offsets(video.video_id)
            if not offsets:
                continue
            estimate = self._costs.estimate(len(offsets), not is_sync)
            if not self._costs.can_afford(report.estimated_usd + estimate, now):
                report.is_budget_exhausted = True
                break
            candidates = builder.build(video)
            requests += [VisionRequest(video.video_id, offset, video.title, candidates) for offset in offsets]
            report.videos += 1
            report.frames += len(offsets)
            report.estimated_usd += estimate
        if is_sync:
            report.failed = self._classify_sync(requests, now)
        else:
            report.batches = self._submit_batches(requests, now)
        return report

    def poll(self) -> PollReport:
        """Imports the results of finished batches and releases the reservation of failed ones."""
        report = PollReport()
        for batch_id, model, prompt_version, estimated, spend_day in self._vision.list_open_batches():
            outcome = self._classifier.fetch_batch(batch_id)
            if outcome.state is BatchState.RUNNING:
                report.running_batches += 1
            elif outcome.state is BatchState.FAILED:
                self._costs.record(-estimated, spend_day)
                self._vision.close_batch(batch_id, "FAILED")
                report.failed_batches += 1
            else:
                candidates = self._vision.list_batch_requests(batch_id)
                judgments = [self._to_judgment(custom_id, raw, candidates[custom_id], model, prompt_version, True) for custom_id, raw in outcome.answers.items() if custom_id in candidates]
                self._vision.save_judgments(judgments)
                self._costs.record(sum(j.cost_usd for j in judgments) - estimated, spend_day)
                self._vision.close_batch(batch_id, "IMPORTED")
                report.imported_batches += 1
                report.judgments += len(judgments)
        return report

    def _list_unjudged_offsets(self, video_id: str) -> list[int]:
        """Returns extracted frames that have no judgment and are not in an open batch."""
        skip = self._vision.list_judged_offsets(video_id, self._model, PROMPT_VERSION) | self._vision.list_pending_offsets(video_id)
        return sorted(self._vision.list_frame_offsets(video_id, only_ok=True) - skip)

    def _classify_sync(self, requests: list[VisionRequest], now: datetime) -> int:
        """Classifies frames one request each, stores the judgments and books the actual cost; returns the number of failed calls."""

        def call(request: VisionRequest) -> RawAnswer | None:
            try:
                return self._classifier.classify(request)
            except OpenAiError:
                return None

        with ThreadPoolExecutor(max_workers=SYNC_WORKERS) as pool:
            answers = list(pool.map(call, requests))
        judgments = [self._to_judgment(r.custom_id, a, r.candidates, self._model, PROMPT_VERSION, False) for r, a in zip(requests, answers, strict=True) if a is not None]
        self._vision.save_judgments(judgments)
        self._costs.record(sum(j.cost_usd for j in judgments), to_spend_day(now))
        return len(requests) - len(judgments)

    def _submit_batches(self, requests: list[VisionRequest], now: datetime) -> int:
        """Submits requests in chunks, records them and reserves their estimated cost; returns the number of batches."""
        batches = 0
        for start in range(0, len(requests), MAX_REQUESTS_PER_BATCH):
            chunk = requests[start : start + MAX_REQUESTS_PER_BATCH]
            estimate = self._costs.estimate(len(chunk), True)
            # reserve before sending: a crash between sending and recording then over-counts spending instead of hiding it
            self._costs.record(estimate, to_spend_day(now))
            try:
                batch_id = self._classifier.submit_batch(chunk)
            except Exception:
                self._costs.record(-estimate, to_spend_day(now))
                raise
            self._vision.add_batch(batch_id, self._model, PROMPT_VERSION, estimate, to_spend_day(now), now, [(r.video_id, r.offset_ms, r.candidates) for r in chunk])
            batches += 1
        return batches

    def _to_judgment(self, custom_id: str, raw: RawAnswer, candidates: tuple[VisionCandidate, ...], model: str, prompt_version: str, is_batch: bool) -> FrameJudgment:
        """Resolves the answer letter and prices the response."""
        video_id, offset = custom_id.rsplit("|", 1)
        game_id = resolve_answer(raw.answer, candidates)
        return FrameJudgment(video_id, int(offset), model, prompt_version, game_id, raw.scene, raw.confidence, raw.input_tokens, raw.output_tokens, self._costs.price(raw.input_tokens, raw.output_tokens, is_batch), is_batch)
