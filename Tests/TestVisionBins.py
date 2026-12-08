"""Tests of bin planning and the majority vote over frame judgments."""

from __future__ import annotations

from GameChatCollector.Domain.Attribution import AttributionSource, LabelType
from GameChatCollector.Domain.Vision import FrameJudgment
from GameChatCollector.Vision.BinAggregator import BinAggregator
from GameChatCollector.Vision.BinPlanner import plan_bins, plan_frame_offsets

MINUTE = 60_000
BIN = 30 * MINUTE


def judgment(offset_ms: int, game_id: str, confidence: float = 0.9) -> FrameJudgment:
    return FrameJudgment("v1", offset_ms, "gpt-5.4-mini", "1", game_id, "gameplay", confidence, 700, 20, 0.0, False)


def test_short_last_bin_is_merged_and_frames_are_evenly_spaced() -> None:
    assert [(b.start_ms, b.end_ms) for b in plan_bins(63 * MINUTE, BIN)] == [(0, BIN), (BIN, 63 * MINUTE)]
    assert plan_frame_offsets(BIN, BIN, 3) == [5 * MINUTE, 15 * MINUTE, 25 * MINUTE]
    assert plan_bins(0, BIN) == []


def test_offsets_stay_inside_short_videos() -> None:
    offsets = plan_frame_offsets(10 * MINUTE, BIN, 3)
    assert len(offsets) == 3 and all(0 <= o < 10 * MINUTE for o in offsets)


def test_majority_wins_and_ties_or_other_game_are_unknown() -> None:
    aggregator = BinAggregator(BIN)
    votes = aggregator.vote(BIN, [judgment(5 * MINUTE, "yt:A"), judgment(15 * MINUTE, "yt:A"), judgment(25 * MINUTE, "NON_GAME")])
    assert votes[0].label_type is LabelType.GAME and votes[0].game_id == "yt:A" and abs(votes[0].confidence - 2 / 3 * 0.9) < 1e-9
    assert aggregator.vote(BIN, [judgment(5 * MINUTE, "yt:A"), judgment(15 * MINUTE, "yt:B"), judgment(25 * MINUTE, "NON_GAME")])[0].label_type is LabelType.UNKNOWN
    assert aggregator.vote(BIN, [judgment(5 * MINUTE, "OTHER_GAME"), judgment(15 * MINUTE, "OTHER_GAME")])[0].label_type is LabelType.UNKNOWN
    assert aggregator.vote(BIN, [judgment(5 * MINUTE, "yt:A"), judgment(15 * MINUTE, "yt:B")])[0].label_type is LabelType.UNKNOWN
    assert aggregator.vote(BIN, [judgment(5 * MINUTE, "ERROR")]) == []


def test_non_game_needs_most_frames() -> None:
    result = BinAggregator(BIN).vote(BIN, [judgment(5 * MINUTE, "NON_GAME"), judgment(15 * MINUTE, "NON_GAME"), judgment(25 * MINUTE, "yt:A")])[0]
    assert result.label_type is LabelType.NON_GAME and result.game_id is None


def test_consecutive_bins_merge_and_unknown_bins_are_left_out() -> None:
    judgments = [judgment(o, "yt:A") for o in (5 * MINUTE, 15 * MINUTE, 25 * MINUTE, 35 * MINUTE, 45 * MINUTE, 55 * MINUTE)]
    judgments += [judgment(65 * MINUTE, "yt:A"), judgment(75 * MINUTE, "yt:B")]
    judgments += [judgment(95 * MINUTE, "yt:B"), judgment(105 * MINUTE, "yt:B"), judgment(115 * MINUTE, "yt:B")]
    evidence = BinAggregator(BIN).aggregate(120 * MINUTE, judgments)
    assert [(e.start_ms, e.end_ms, e.game_id) for e in evidence] == [(0, 2 * BIN, "yt:A"), (3 * BIN, 4 * BIN, "yt:B")]
    assert all(e.source is AttributionSource.VISION for e in evidence)
