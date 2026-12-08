"""Draws a seeded, stratified random sample of segments and renders it as annotation CSV rows."""

from __future__ import annotations

import random
from collections import defaultdict

from GameChatCollector.Annotation.AnnotationRecords import COLUMNS, SegmentRecord, format_timestamp


def allocate_sizes(available: dict[str, int], size: int, minimum: int) -> dict[str, int]:
    """Splits size over strata proportionally to their counts, giving each at least min(minimum, count)."""
    allocation = {stratum: min(count, minimum) for stratum, count in available.items()}
    # when the minimums alone exceed the budget, trim the largest allocations first
    while sum(allocation.values()) > size:
        largest = max(allocation, key=lambda stratum: (allocation[stratum], stratum))
        allocation[largest] -= 1
    remaining = size - sum(allocation.values())
    while remaining > 0:
        capacity = {stratum: available[stratum] - allocation[stratum] for stratum in available if available[stratum] > allocation[stratum]}
        if not capacity:
            break
        total = sum(capacity.values())
        shares = {stratum: min(capacity[stratum], remaining * capacity[stratum] // total) for stratum in capacity}
        granted = sum(shares.values())
        if granted == 0:
            # fewer slots left than strata: hand them out by largest capacity
            for stratum in sorted(capacity, key=lambda s: (-capacity[s], s))[:remaining]:
                shares[stratum] = 1
            granted = min(remaining, len(capacity))
        for stratum, share in shares.items():
            allocation[stratum] += share
        remaining -= granted
    return allocation


class SegmentSampler:
    """Samples segments per attribution source with a fixed seed so that a draw can be reproduced."""

    def __init__(self, seed: int = 0, minimum_per_stratum: int = 20) -> None:
        """Sets the random seed and the minimum number of items per stratum."""
        self._seed = seed
        self._minimum = minimum_per_stratum

    def sample(self, records: list[SegmentRecord], size: int) -> list[SegmentRecord]:
        """Returns up to size records, stratified by source, in a seeded shuffled order."""
        random_source = random.Random(self._seed)
        strata: dict[str, list[SegmentRecord]] = defaultdict(list)
        for record in sorted(records, key=lambda r: (r.video_id, r.start_ms)):
            strata[record.stratum].append(record)
        allocation = allocate_sizes({stratum: len(items) for stratum, items in strata.items()}, size, self._minimum)
        chosen: list[SegmentRecord] = []
        for stratum in sorted(strata):
            chosen.extend(random_source.sample(strata[stratum], allocation[stratum]))
        random_source.shuffle(chosen)
        return chosen

    def build_rows(self, sampled: list[SegmentRecord], calibration_size: int) -> list[dict[str, str]]:
        """Builds CSV rows; the first calibration_size records are repeated at the end for the second annotator."""
        calibration = sampled[:calibration_size]
        rows = [self._build_row(record, is_calibration=False) for record in sampled[calibration_size:]]
        rows.extend(self._build_row(record, is_calibration=True) for record in calibration)
        rows.extend(self._build_row(record, is_calibration=True) for record in calibration)
        return rows

    @staticmethod
    def _build_row(record: SegmentRecord, is_calibration: bool) -> dict[str, str]:
        """Renders one record with empty human columns."""
        row = dict.fromkeys(COLUMNS, "")
        row.update(
            {
                "segment_key": record.segment_key,
                "is_calibration": "y" if is_calibration else "",
                "video_url": f"https://www.youtube.com/watch?v={record.video_id}&t={record.start_ms // 1000}",
                "video_title": record.video_title,
                "channel_title": record.channel_title,
                "start": format_timestamp(record.start_ms),
                "end": format_timestamp(record.end_ms),
                "predicted_game_title": record.game_title,
                "predicted_game_id": record.game_id or "",
                "predicted_label_type": record.label_type.value,
                "predicted_source": record.source or "",
            }
        )
        return row
