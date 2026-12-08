"""Tests of segment sampling, annotation statistics and the annotate CLI."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from GameChatCollector.Annotation.AnnotationEvaluator import AnnotationEvaluator, cohen_kappa, wilson_interval
from GameChatCollector.Annotation.AnnotationRecords import COLUMNS, SegmentRecord, format_timestamp
from GameChatCollector.Annotation.SegmentSampler import SegmentSampler, allocate_sizes
from GameChatCollector.Cli import app
from GameChatCollector.Domain.Attribution import AttributionSource, Game, GameSegment, LabelType
from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository


def build_record(index: int, source: str | None, label: LabelType = LabelType.GAME) -> SegmentRecord:
    return SegmentRecord(f"v{index}", 0, 3_725_000, label, "g:a" if label is LabelType.GAME else None, "ゲームA" if label is LabelType.GAME else "", source, "題名", "ch")


def seed_catalog(path: Path) -> None:
    collection, attribution = CollectionRepository(path), AttributionRepository(path)
    attribution.upsert_games([Game("g:a", "ゲームA")])
    plan = [("CHAPTER", 6, LabelType.GAME), ("GAME_CARD", 6, LabelType.GAME), ("TITLE", 3, LabelType.GAME), (None, 2, LabelType.UNKNOWN)]
    number = 0
    for source, count, label in plan:
        for _ in range(count):
            state = VideoState.ATTRIBUTED if number % 2 == 0 else VideoState.ENDED
            collection.save_video(Video(f"v{number}", "UCa", state, datetime(2026, 12, 1, tzinfo=UTC), title=f"題名{number}"))
            segment = GameSegment(f"v{number}", 0, 60_000, label, "g:a" if label is LabelType.GAME else None, AttributionSource[source] if source else None, None, 0.9, False, "", "r1")
            attribution.save_segments(f"v{number}", [segment])
            number += 1


def test_allocation_is_proportional_with_minimum_and_capped() -> None:
    allocation = allocate_sizes({"A": 1000, "B": 100, "C": 5}, 100, 10)
    assert sum(allocation.values()) == 100 and allocation["C"] == 5 and allocation["B"] >= 10 and allocation["A"] > allocation["B"]
    assert allocate_sizes({"A": 3, "B": 2}, 100, 10) == {"A": 3, "B": 2}
    assert sum(allocate_sizes({"A": 50, "B": 50, "C": 50}, 20, 20).values()) == 20


def test_sample_is_seeded_and_stratified() -> None:
    records = [build_record(i, "CHAPTER") for i in range(50)] + [build_record(100 + i, "TITLE") for i in range(50)] + [build_record(200 + i, None, LabelType.UNKNOWN) for i in range(5)]
    first = SegmentSampler(seed=1, minimum_per_stratum=5).sample(records, 30)
    assert first == SegmentSampler(seed=1, minimum_per_stratum=5).sample(records, 30)
    assert first != SegmentSampler(seed=2, minimum_per_stratum=5).sample(records, 30)
    assert {r.stratum for r in first} == {"CHAPTER", "TITLE", "UNKNOWN"} and len(first) == 30


def test_rows_repeat_calibration_items_and_leave_human_columns_empty() -> None:
    sampled = [build_record(i, "CHAPTER") for i in range(5)]
    rows = SegmentSampler().build_rows(sampled, 2)
    assert len(rows) == 3 + 2 * 2 and [r["is_calibration"] for r in rows] == ["", "", "", "y", "y", "y", "y"] and rows[3]["segment_key"] == rows[5]["segment_key"]
    first = rows[0]
    assert first["video_url"].endswith("&t=0") and first["start"] == "0:00:00" and first["end"] == "1:02:05"
    assert all(first[c] == "" for c in COLUMNS[-5:]) and format_timestamp(59_999) == "0:00:59"


def test_wilson_and_kappa_known_values() -> None:
    lower, upper = wilson_interval(8, 10)
    assert lower == pytest.approx(0.490, abs=0.002) and upper == pytest.approx(0.943, abs=0.002)
    assert wilson_interval(0, 0) == (0.0, 1.0)
    assert cohen_kappa([("GAME", "GAME")] * 4 + [("NON_GAME", "NON_GAME")] * 4 + [("GAME", "NON_GAME"), ("NON_GAME", "GAME")]) == pytest.approx(0.6)
    assert cohen_kappa([("GAME", "GAME")] * 3) is None and cohen_kappa([]) is None


def annotated(key: str, source: str, label: str, correct: str, gold: str, annotator: str) -> dict[str, str]:
    row = dict.fromkeys(COLUMNS, "")
    row.update({"segment_key": key, "predicted_source": source, "predicted_label_type": label, "is_correct": correct, "gold_label_type": gold, "annotator": annotator})
    return row


def test_evaluation_scores_sources_confusion_and_kappa() -> None:
    rows = [
        annotated("a:0", "CHAPTER", "GAME", "y", "GAME", "p"),
        annotated("b:0", "CHAPTER", "GAME", "n", "NON_GAME", "p"),
        annotated("c:0", "", "UNKNOWN", "y", "UNKNOWN", "p"),
        annotated("d:0", "TITLE", "GAME", "", "", ""),
        annotated("a:0", "CHAPTER", "GAME", "y", "GAME", "q"),
        annotated("b:0", "CHAPTER", "GAME", "y", "GAME", "q"),
    ]
    evaluator = AnnotationEvaluator()
    result = evaluator.evaluate(rows)
    scores = {s.name: (s.correct, s.total) for s in result.strata}
    assert scores == {"CHAPTER": (1, 2), "UNKNOWN": (1, 1)} and result.overall is not None and result.overall.total == 3
    assert result.unannotated == 1 and result.confusion[("GAME", "NON_GAME")] == 1 and result.kappa_items == 2
    assert "Cohen's kappa" in evaluator.render_markdown(result, "x.csv")


def test_cli_sample_then_evaluate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_catalog(tmp_path / "Data" / "Catalog.sqlite")
    monkeypatch.setenv("CONFIG_DIR", str(Path(__file__).resolve().parents[1] / "Config"))
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    out = tmp_path / "Annotation" / "Round.csv"
    result = runner.invoke(app, ["annotate", "sample", "--out", str(out), "--size", "10", "--calibration", "2", "--minimum-per-source", "2"])
    assert result.exit_code == 0 and "sampled=10 rows=12" in result.output
    with out.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 12 and {r["predicted_source"] for r in rows} >= {"CHAPTER", "GAME_CARD", "TITLE", ""}
    only_chat = runner.invoke(app, ["annotate", "sample", "--out", str(out), "--size", "50", "--normalized-only"])
    assert "segments=9 " in only_chat.output
    for row in rows:
        row["is_correct"] = "y"
    with out.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    evaluated = runner.invoke(app, ["annotate", "evaluate", str(out)])
    assert evaluated.exit_code == 0 and (tmp_path / "Annotation" / "Round.md").exists() and "ALL" in evaluated.output
