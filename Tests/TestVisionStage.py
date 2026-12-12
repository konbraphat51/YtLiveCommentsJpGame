"""Tests of the vision classification stage and candidate building with a fake classifier (never spends money)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Domain.Vision import RawAnswer, RunPolicy, VisionRequest
from GameChatCollector.Stages.VisionClassificationStage import VisionClassificationStage
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.CandidateBuilder import CandidateBuilder
from GameChatCollector.Vision.CostTracker import CostTracker, PriceTable
from GameChatCollector.Vision.VideoSelector import VisionVideoSelector
from GameChatCollector.Vision.VisionClassifier import BatchOutcome, BatchState, VisionClassifier
from GameChatCollector.Vision.VisionPrompt import PROMPT_VERSION

NOW = datetime(2026, 12, 9, 3, tzinfo=UTC)
PRICES = Path(__file__).resolve().parents[1] / "Config" / "VisionPrices.yaml"
MODEL = "gpt-5.4-mini"
MINUTE = 60_000


class FakeClassifier(VisionClassifier):
    """Answers the first candidate letter; batches complete when told to."""

    def __init__(self) -> None:
        self.sync_calls: list[VisionRequest] = []
        self.batches: dict[str, list[VisionRequest]] = {}
        self.outcome = BatchOutcome(BatchState.RUNNING)

    def classify(self, request: VisionRequest) -> RawAnswer:
        self.sync_calls.append(request)
        return RawAnswer("A", "gameplay", 0.9, 750, 20)

    def submit_batch(self, requests: list[VisionRequest]) -> str:
        batch_id = f"batch-{len(self.batches)}"
        self.batches[batch_id] = requests
        return batch_id

    def fetch_batch(self, batch_id: str) -> BatchOutcome:
        if self.outcome.state is BatchState.COMPLETED:
            return BatchOutcome(BatchState.COMPLETED, {r.custom_id: RawAnswer("B", "gameplay", 0.8, 750, 20) for r in self.batches[batch_id]})
        return self.outcome


def build_stage(tmp_path: Path, classifier: FakeClassifier, daily: float = 1.0, total: float = 9.0) -> tuple[VisionClassificationStage, VisionRepository, CostTracker]:
    collection = CollectionRepository(tmp_path / "Catalog.sqlite")
    vision = VisionRepository(tmp_path / "Catalog.sqlite")
    start = NOW - timedelta(hours=10)
    video = Video("v1", "UCa", VideoState.NORMALIZED, NOW, title="【テスト】", actual_start=start, actual_end=start + timedelta(minutes=30), game_card_channel_id="UCgame", game_card_title="カードのゲーム")
    collection.save_video(video)
    for offset in (5 * MINUTE, 15 * MINUTE, 25 * MINUTE):
        vision.save_frame("v1", offset, True, NOW)
    selector = VisionVideoSelector(collection, RunPolicy.ALWAYS, lambda v: False)
    costs = CostTracker(PriceTable.load(PRICES), vision, MODEL, daily, total)
    others = [Video(f"x{i}", "UCz", VideoState.ENDED, NOW, game_card_channel_id=f"UCx{i}", game_card_title="x") for i in range(3)]
    builder = CandidateBuilder({}, [video, *others], lambda v: [])
    return VisionClassificationStage(vision, selector, classifier, lambda: builder, costs, MODEL, lambda: NOW), vision, costs


def test_sync_run_stores_judgments_books_cost_and_is_cached(tmp_path: Path) -> None:
    classifier = FakeClassifier()
    stage, vision, costs = build_stage(tmp_path, classifier)
    report = stage.submit(5, is_sync=True)
    assert (report.videos, report.frames, report.failed) == (1, 3, 0) and len(classifier.sync_calls) == 3
    judgments = vision.list_judgments("v1", MODEL, PROMPT_VERSION)
    assert len({j.game_id for j in judgments}) == 1 and not judgments[0].is_batch
    assert vision.get_total_spend() == pytest.approx(3 * (750 * 0.75 + 20 * 4.5) / 1e6)
    assert stage.submit(5, is_sync=True).videos == 0 and len(classifier.sync_calls) == 3
    assert costs.remaining(NOW) < 1.0


def test_budget_caps_refuse_submission_before_any_call(tmp_path: Path) -> None:
    classifier = FakeClassifier()
    stage, _, _ = build_stage(tmp_path, classifier, daily=0.001)
    report = stage.submit(5, is_sync=True)
    assert report.is_budget_exhausted and report.videos == 0 and classifier.sync_calls == []
    stage, _, _ = build_stage(tmp_path / "B", classifier, daily=1.0, total=0.0)
    assert stage.submit(5, is_sync=False).is_budget_exhausted and classifier.batches == {}


def test_batch_reserves_cost_then_poll_imports_and_settles(tmp_path: Path) -> None:
    classifier = FakeClassifier()
    stage, vision, costs = build_stage(tmp_path, classifier)
    report = stage.submit(5, is_sync=False)
    assert (report.batches, report.frames) == (1, 3) and vision.get_spend(date(2026, 12, 9)) == pytest.approx(costs.estimate(3, True))
    assert stage.submit(5, is_sync=False).batches == 0
    assert stage.poll().running_batches == 1 and vision.list_judgments("v1", MODEL, PROMPT_VERSION) == []
    classifier.outcome = BatchOutcome(BatchState.COMPLETED)
    poll = stage.poll()
    assert (poll.imported_batches, poll.judgments) == (1, 3)
    judgments = vision.list_judgments("v1", MODEL, PROMPT_VERSION)
    letters = classifier.batches["batch-0"][0].candidates
    assert judgments[0].is_batch and judgments[0].game_id == letters[1].game_id
    assert vision.get_total_spend() == pytest.approx(3 * (750 * 0.75 + 20 * 4.5) / 1e6 / 2)
    assert stage.poll().imported_batches == 0


def test_failed_batch_releases_its_reservation_and_frames_are_retried(tmp_path: Path) -> None:
    classifier = FakeClassifier()
    stage, vision, _ = build_stage(tmp_path, classifier)
    stage.submit(5, is_sync=False)
    classifier.outcome = BatchOutcome(BatchState.FAILED)
    assert stage.poll().failed_batches == 1 and vision.get_total_spend() == pytest.approx(0.0)
    assert stage.submit(5, is_sync=False).frames == 3


def test_candidates_hold_card_title_games_usual_games_and_padding(tmp_path: Path) -> None:
    def card_video(video_id: str, channel: str, card: str | None) -> Video:
        return Video(video_id, channel, VideoState.ENDED, NOW, game_card_channel_id=card, game_card_title=card)

    videos = [card_video(f"u{i}", "UCa", f"UCusual{i % 2}") for i in range(4)] + [card_video(f"c{i}", "UCb", f"UCcommon{i}") for i in range(12)]
    target = card_video("target", "UCa", "UCtarget")
    builder = CandidateBuilder({"yt:UCtarget": "対象ゲーム", "g:title": "タイトルのゲーム"}, videos, lambda v: ["g:title"])
    candidates = builder.build(target)
    ids = [c.game_id for c in candidates]
    assert len(ids) == 8 == len(set(ids)) and {"yt:UCtarget", "g:title", "yt:UCusual0", "yt:UCusual1"} <= set(ids)
    assert next(c.title for c in candidates if c.game_id == "yt:UCtarget") == "対象ゲーム"
    assert builder.build(target) == candidates


class CrashingClassifier(FakeClassifier):
    """Records the spending seen at send time, then fails like a lost connection."""

    def __init__(self, vision: list[VisionRepository]) -> None:
        super().__init__()
        self.vision = vision
        self.spend_at_send = -1.0

    def submit_batch(self, requests: list[VisionRequest]) -> str:
        self.spend_at_send = self.vision[0].get_total_spend()
        raise ConnectionError("network down")


def test_batch_cost_is_reserved_before_sending_and_released_if_sending_fails(tmp_path: Path) -> None:
    holder: list[VisionRepository] = []
    classifier = CrashingClassifier(holder)
    stage, vision, _ = build_stage(tmp_path, classifier)
    holder.append(vision)
    with pytest.raises(ConnectionError):
        stage.submit(5, is_sync=False)
    assert classifier.spend_at_send > 0
    assert vision.get_total_spend() == pytest.approx(0)


def test_affordable_frames_subtract_the_frames_already_waiting(tmp_path: Path) -> None:
    stage, vision, costs = build_stage(tmp_path, FakeClassifier(), daily=costs_for_frames(10))
    # three extracted frames wait for a judgment, so 10 affordable frames leave room for 7 more
    assert vision.count_unjudged_frames(MODEL, PROMPT_VERSION) == 3
    assert stage.count_affordable_new_frames() == 7
    stage.submit(5, is_sync=False)
    assert vision.count_unjudged_frames(MODEL, PROMPT_VERSION) == 0


def costs_for_frames(frames: int) -> float:
    """Daily budget that pays for exactly this many batch frames (plus a hair for rounding)."""
    costs = CostTracker(PriceTable.load(PRICES), VisionRepository(Path(":memory:")), MODEL, 1.0, 9.0)
    return costs.estimate(frames, True) * 1.0001


class ExplodingSelector(VisionVideoSelector):
    """Fails if the finished videos are listed (they should not be when no frame waits)."""

    def __init__(self) -> None:
        pass

    def list_eligible(self) -> list[Video]:
        raise AssertionError("listed every finished video although no frame was waiting")


def test_submit_with_no_waiting_frame_skips_listing_the_videos(tmp_path: Path) -> None:
    stage, vision, costs = build_stage(tmp_path, FakeClassifier())
    stage.submit(5, is_sync=True)
    idle = VisionClassificationStage(vision, ExplodingSelector(), FakeClassifier(), lambda: CandidateBuilder({}, [], lambda v: []), costs, MODEL, lambda: NOW)

    assert idle.submit(5, is_sync=True).videos == 0
