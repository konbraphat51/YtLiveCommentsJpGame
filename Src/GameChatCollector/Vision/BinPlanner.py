"""Splits a video into time bins and chooses the frame offsets of each bin."""

from __future__ import annotations

from GameChatCollector.Domain.Vision import VisionBin

# a final bin shorter than this is merged into the previous one
MIN_LAST_BIN_MS = 5 * 60_000


def plan_bins(duration_ms: int, bin_ms: int) -> list[VisionBin]:
    """Returns bins of bin_ms covering [0, duration_ms); a short final bin is merged into the previous one."""
    if duration_ms <= 0 or bin_ms <= 0:
        return []
    starts = list(range(0, duration_ms, bin_ms))
    if len(starts) > 1 and duration_ms - starts[-1] < MIN_LAST_BIN_MS:
        starts.pop()
    return [VisionBin(index, start, starts[index + 1] if index + 1 < len(starts) else duration_ms) for index, start in enumerate(starts)]


def plan_frame_offsets(duration_ms: int, bin_ms: int, frames_per_bin: int) -> list[int]:
    """Returns whole-second frame offsets, evenly spaced inside each bin (1/6, 3/6 and 5/6 for three frames)."""
    offsets: list[int] = []
    for bin_ in plan_bins(duration_ms, bin_ms):
        length = bin_.end_ms - bin_.start_ms
        for slot in range(frames_per_bin):
            raw = bin_.start_ms + length * (2 * slot + 1) // (2 * frames_per_bin)
            offsets.append(min(max(round(raw / 1000) * 1000, 0), max(duration_ms - 1000, 0)))
    return sorted(set(offsets))
