"""Scores filled annotation rows: accuracy per source with Wilson intervals, label confusion and Cohen's kappa."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from GameChatCollector.Annotation.AnnotationRecords import UNKNOWN_STRATUM

LABEL_TYPES = ("GAME", "NON_GAME", "UNKNOWN")


def wilson_interval(correct: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Returns the Wilson score interval of a proportion (95% by default); (0, 1) when total is 0."""
    if total == 0:
        return 0.0, 1.0
    proportion = correct / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, center - margin), min(1.0, center + margin)


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Returns Cohen's kappa of paired labels, or None when it is undefined (no pairs or chance agreement 1)."""
    if not pairs:
        return None
    total = len(pairs)
    observed = sum(a == b for a, b in pairs) / total
    first, second = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(first[label] * second[label] for label in first) / (total * total)
    if expected == 1:
        return None
    return (observed - expected) / (1 - expected)


@dataclass(frozen=True)
class StratumScore:
    """Accuracy of one attribution source."""

    name: str
    total: int
    correct: int
    lower: float
    upper: float

    @property
    def accuracy(self) -> float:
        """Share of correct items (0 when empty)."""
        return self.correct / self.total if self.total else 0.0


@dataclass
class EvaluationResult:
    """Everything the Markdown report shows."""

    strata: list[StratumScore] = field(default_factory=list)
    overall: StratumScore | None = None
    confusion: dict[tuple[str, str], int] = field(default_factory=dict)
    kappa: float | None = None
    kappa_items: int = 0
    unannotated: int = 0


def stratum_of_row(row: dict[str, str]) -> str:
    """Returns the sampling stratum of a CSV row (the predicted source, or UNKNOWN)."""
    source = row.get("predicted_source", "").strip()
    return UNKNOWN_STRATUM if not source or row.get("predicted_label_type") == "UNKNOWN" else source


def build_score(name: str, flags: list[bool]) -> StratumScore:
    """Builds the score of a list of correct/incorrect flags."""
    correct = sum(flags)
    lower, upper = wilson_interval(correct, len(flags))
    return StratumScore(name, len(flags), correct, lower, upper)


class AnnotationEvaluator:
    """Computes the validation statistics of an annotated CSV."""

    def evaluate(self, rows: list[dict[str, str]]) -> EvaluationResult:
        """Scores rows; a segment annotated twice counts once for accuracy (first judged row) and feeds kappa."""
        result = EvaluationResult()
        judged: dict[str, dict[str, str]] = {}
        labeled: dict[str, dict[str, str]] = defaultdict(dict)
        for row in rows:
            key = row["segment_key"]
            if row.get("is_correct", "").strip().lower() in ("y", "n") and key not in judged:
                judged[key] = row
            gold = row.get("gold_label_type", "").strip().upper()
            annotator = row.get("annotator", "").strip()
            if gold in LABEL_TYPES and annotator:
                labeled[key].setdefault(annotator, gold)
        result.unannotated = len({row["segment_key"] for row in rows} - set(judged))

        by_stratum: dict[str, list[bool]] = defaultdict(list)
        for row in judged.values():
            by_stratum[stratum_of_row(row)].append(row["is_correct"].strip().lower() == "y")
        result.strata = [build_score(name, by_stratum[name]) for name in sorted(by_stratum)]
        result.overall = build_score("ALL", [flag for flags in by_stratum.values() for flag in flags])

        predicted_by_key = {row["segment_key"]: row.get("predicted_label_type", "") for row in rows}
        confusion: Counter[tuple[str, str]] = Counter()
        pairs: list[tuple[str, str]] = []
        for key, by_annotator in labeled.items():
            gold_values = list(by_annotator.values())
            confusion[(predicted_by_key[key], gold_values[0])] += 1
            if len(gold_values) >= 2:
                pairs.append((gold_values[0], gold_values[1]))
        result.confusion = dict(confusion)
        result.kappa, result.kappa_items = cohen_kappa(pairs), len(pairs)
        return result

    def render_markdown(self, result: EvaluationResult, source_name: str) -> str:
        """Renders the evaluation as a Markdown report."""
        lines = [f"# Annotation evaluation: {source_name}", "", "## Accuracy per source (Wilson 95% interval)", "", "| Source | Items | Correct | Accuracy | 95% CI |", "| --- | ---: | ---: | ---: | --- |"]
        for score in [*result.strata, *([result.overall] if result.overall else [])]:
            lines.append(f"| {score.name} | {score.total} | {score.correct} | {score.accuracy:.1%} | {score.lower:.1%} - {score.upper:.1%} |")
        lines += ["", f"Segments without an is_correct judgement: {result.unannotated}", "", "## Label type confusion (rows: predicted, columns: gold)", "", "| predicted \\ gold | " + " | ".join(LABEL_TYPES) + " |", "| --- | " + " | ".join("---:" for _ in LABEL_TYPES) + " |"]
        for predicted in LABEL_TYPES:
            lines.append(f"| {predicted} | " + " | ".join(str(result.confusion.get((predicted, gold), 0)) for gold in LABEL_TYPES) + " |")
        kappa = "n/a (needs gold_label_type from two annotators on the same segments)" if result.kappa is None else f"{result.kappa:.3f}"
        lines += ["", "## Inter-annotator agreement", "", f"Cohen's kappa on gold_label_type: {kappa} (items: {result.kappa_items})", ""]
        return "\n".join(lines)
