"""Tests of the vision tables and the cost tracker's budget caps."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from GameChatCollector.Domain.Vision import FrameJudgment, VisionCandidate
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.CostTracker import CostTracker, PriceTable

NOW = datetime(2026, 12, 9, 3, tzinfo=UTC)
PRICES = Path(__file__).resolve().parents[1] / "Config" / "VisionPrices.yaml"


def build_tracker(tmp_path: Path, daily: float = 1.0, total: float = 9.0, model: str = "gpt-5.4-mini") -> tuple[CostTracker, VisionRepository]:
    repository = VisionRepository(tmp_path / "Catalog.sqlite")
    return CostTracker(PriceTable.load(PRICES), repository, model, daily, total), repository


def test_prices_follow_the_config_and_batch_is_half(tmp_path: Path) -> None:
    tracker, _ = build_tracker(tmp_path)
    assert tracker.price(1_000_000, 1_000_000, False) == pytest.approx(5.25)
    assert tracker.price(1_000_000, 1_000_000, True) == pytest.approx(2.625)
    assert tracker.estimate(1000, True) == pytest.approx(1000 * (800 * 0.75 + 40 * 4.5) / 1e6 / 2)
    with pytest.raises(ValueError):
        build_tracker(tmp_path, model="unknown-model")


def test_daily_and_lifetime_caps_both_limit_spending(tmp_path: Path) -> None:
    tracker, repository = build_tracker(tmp_path, daily=1.0, total=1.5)
    assert tracker.remaining(NOW) == pytest.approx(1.0)
    tracker.record(0.9, date(2026, 12, 8))
    assert tracker.remaining(NOW) == pytest.approx(0.6)
    tracker.record(0.8, date(2026, 12, 9))
    assert tracker.remaining(NOW) == pytest.approx(0.0)
    assert not tracker.can_afford(0.01, NOW)
    assert repository.get_total_spend() == pytest.approx(1.7)
    tracker.record(-0.8, date(2026, 12, 9))
    assert tracker.can_afford(0.5, NOW) and not tracker.can_afford(0.7, NOW)


def test_frames_judgments_and_batches_round_trip(tmp_path: Path) -> None:
    repository = VisionRepository(tmp_path / "Catalog.sqlite")
    repository.save_frame("v1", 1000, True, NOW)
    repository.save_frame("v1", 2000, False, NOW)
    assert repository.list_frame_offsets("v1") == {1000, 2000} and repository.list_frame_offsets("v1", only_ok=True) == {1000}
    judgment = FrameJudgment("v1", 1000, "m", "1", "yt:A", "gameplay", 0.9, 700, 20, 0.001, False)
    repository.save_judgments([judgment, judgment])
    assert repository.list_judgments("v1", "m", "1") == [judgment] and repository.list_judged_offsets("v1", "m", "2") == set()
    candidates = (VisionCandidate("yt:A", "ゲームA"),)
    repository.add_batch("b1", "m", "1", 0.01, date(2026, 12, 9), NOW, [("v1", 1000, candidates)])
    assert repository.list_pending_offsets("v1") == {1000} and repository.list_batch_requests("b1") == {"v1|1000": candidates}
    assert [b[0] for b in repository.list_open_batches()] == ["b1"]
    repository.close_batch("b1", "IMPORTED")
    assert repository.list_open_batches() == [] and repository.list_pending_offsets("v1") == set()
