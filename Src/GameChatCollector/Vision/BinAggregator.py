"""Turns stored frame judgments into game evidence: a majority vote per bin, then merging equal neighbours."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from GameChatCollector.Domain.Attribution import AttributionSource, Evidence, LabelType
from GameChatCollector.Domain.Vision import ERROR_ANSWER, NON_GAME_ANSWER, OTHER_GAME_ANSWER, FrameJudgment, VisionBin
from GameChatCollector.Vision.BinPlanner import plan_bins


@dataclass(frozen=True)
class BinResult:
    """The vote of one bin."""

    bin: VisionBin
    label_type: LabelType
    game_id: str | None
    confidence: float
    detail: str


class BinAggregator:
    """Majority of the frame answers per bin; a tie or an unknown game gives UNKNOWN. Pure, offline logic."""

    def __init__(self, bin_ms: int) -> None:
        """Creates the aggregator for bins of bin_ms."""
        self._bin_ms = bin_ms

    def vote(self, duration_ms: int, judgments: list[FrameJudgment]) -> list[BinResult]:
        """Returns one result per bin that has at least one usable judgment."""
        results: list[BinResult] = []
        for bin_ in plan_bins(duration_ms, self._bin_ms):
            inside = [j for j in judgments if bin_.start_ms <= j.offset_ms < bin_.end_ms and j.game_id != ERROR_ANSWER]
            if inside:
                results.append(self._vote_bin(bin_, inside))
        return results

    def aggregate(self, duration_ms: int, judgments: list[FrameJudgment]) -> list[Evidence]:
        """Returns VISION evidence: consecutive bins with the same label merge into one range; UNKNOWN bins are left out."""
        merged: list[tuple[BinResult, int, list[float]]] = []
        for result in self.vote(duration_ms, judgments):
            if result.label_type is LabelType.UNKNOWN:
                continue
            if merged and merged[-1][0].label_type is result.label_type and merged[-1][0].game_id == result.game_id and merged[-1][0].bin.end_ms == result.bin.start_ms:
                first, _, confidences = merged[-1]
                merged[-1] = (first, result.bin.end_ms, [*confidences, result.confidence])
            else:
                merged.append((result, result.bin.end_ms, [result.confidence]))
        return [Evidence(AttributionSource.VISION, first.label_type, first.game_id, sum(c) / len(c), first.detail, first.bin.start_ms, end) for first, end, c in merged]

    @staticmethod
    def _vote_bin(bin_: VisionBin, judgments: list[FrameJudgment]) -> BinResult:
        """Counts the answers of one bin; a strict majority wins."""
        counts = Counter(j.game_id for j in judgments)
        answer, votes = counts.most_common(1)[0]
        detail = ", ".join(f"{a}x{n}" for a, n in counts.most_common())
        is_tie = len(counts) > 1 and counts.most_common(2)[1][1] == votes
        if is_tie or votes * 2 <= len(judgments) or answer == OTHER_GAME_ANSWER:
            return BinResult(bin_, LabelType.UNKNOWN, None, 0.0, detail)
        agreeing = [j.confidence for j in judgments if j.game_id == answer]
        confidence = votes / len(judgments) * sum(agreeing) / len(agreeing)
        if answer == NON_GAME_ANSWER:
            return BinResult(bin_, LabelType.NON_GAME, None, confidence, detail)
        return BinResult(bin_, LabelType.GAME, answer, confidence, detail)
