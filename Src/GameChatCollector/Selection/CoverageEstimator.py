"""Estimates how many eligible channels exist from the overlap of two discovery sources (Chapman capture-recapture)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from GameChatCollector.Selection.CandidateSources import ROSTER_SOURCE_PREFIX, SEARCH_SOURCE
from GameChatCollector.Selection.ChannelEligibilityEvaluator import EligibilityStatus
from GameChatCollector.Storage.CatalogRepository import CandidateRecord, EligibilityRecord


@dataclass(frozen=True)
class CoverageEstimate:
    """Capture-recapture result over the PASSED channels of one cohort."""

    search_count: int
    roster_count: int
    both_count: int
    union_count: int
    population_estimate: float
    standard_error: float
    search_coverage: float

    @property
    def interval_95(self) -> tuple[float, float]:
        """Returns the normal-approximation 95% interval of the population estimate (lower bound is the observed union)."""
        margin = 1.96 * self.standard_error
        return max(self.population_estimate - margin, float(self.union_count)), self.population_estimate + margin

    @property
    def is_reliable(self) -> bool:
        """Returns False when the sources do not overlap, so the estimate has no basis."""
        return self.both_count > 0


class CoverageEstimator:
    """Lincoln-Petersen estimate (Chapman's bias-corrected form) of the eligible population, assuming independent sources."""

    def estimate(self, records: list[EligibilityRecord], candidates: list[CandidateRecord]) -> CoverageEstimate:
        """Counts PASSED channels found by the search frame, by any roster source and by both.

        Args:
            records: Evaluations of one policy version and reference date.
            candidates: Candidates with the sources that found them.
        """
        passed = {r.channel_id for r in records if r.status == EligibilityStatus.PASSED}
        sources = {c.channel_id: c.sources for c in candidates}
        in_search = {i for i in passed if SEARCH_SOURCE in sources.get(i, [])}
        in_roster = {i for i in passed if any(s.startswith(ROSTER_SOURCE_PREFIX) for s in sources.get(i, []))}
        return self.compute(len(in_search), len(in_roster), len(in_search & in_roster), len(in_search | in_roster))

    @staticmethod
    def compute(search_count: int, roster_count: int, both_count: int, union_count: int) -> CoverageEstimate:
        """Applies Chapman's formula N = (n1+1)(n2+1)/(m+1) - 1 with its variance."""
        n1, n2, m = search_count, roster_count, both_count
        population = (n1 + 1) * (n2 + 1) / (m + 1) - 1
        variance = (n1 + 1) * (n2 + 1) * (n1 - m) * (n2 - m) / ((m + 1) ** 2 * (m + 2))
        coverage = n1 / population if population > 0 else 0.0
        return CoverageEstimate(n1, n2, m, union_count, population, math.sqrt(variance), coverage)

    @staticmethod
    def format_markdown(estimate: CoverageEstimate) -> list[str]:
        """Returns the Markdown lines of the coverage section of the cohort report."""
        low, high = estimate.interval_95
        lines = [
            "## Coverage (capture-recapture over PASSED channels)",
            "",
            "| Item | Value |",
            "| --- | --- |",
            f"| Found by search frame | {estimate.search_count} |",
            f"| Found by roster sources | {estimate.roster_count} |",
            f"| Found by both | {estimate.both_count} |",
            f"| Found by either (observed) | {estimate.union_count} |",
            f"| Estimated eligible population (Chapman) | {estimate.population_estimate:.0f} (95% {low:.0f}-{high:.0f}) |",
            f"| Estimated coverage of the search frame | {estimate.search_coverage:.0%} |",
            "",
            "The estimate assumes the two sources find channels independently. Both favor active, well-known channels, so it is more likely a lower bound than an upper bound.",
        ]
        if not estimate.is_reliable:
            lines.append("The sources share no channel, so the estimate has no basis.")
        return lines + [""]
