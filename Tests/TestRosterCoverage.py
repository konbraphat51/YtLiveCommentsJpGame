"""Tests of roster ingestion, the capture-recapture coverage estimate and the policy carry-over."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest

from Factories import build_channel, load_policy
from GameChatCollector.Selection.CandidateSources import CsvCandidateSource
from GameChatCollector.Selection.ChannelMetrics import ChannelMetrics
from GameChatCollector.Selection.ChannelTypeScreener import ChannelTypeReviewBook, ChannelTypeScreener
from GameChatCollector.Selection.CohortReporter import CohortReporter
from GameChatCollector.Selection.CoverageEstimator import CoverageEstimator
from GameChatCollector.Selection.EligibilityCriteria import build_default_criteria
from GameChatCollector.Selection.EligibilityRejudger import EligibilityRejudger
from GameChatCollector.Selection.PolicyCarryOver import PolicyCarryOver
from GameChatCollector.Storage.CatalogRepository import CandidateRecord, CatalogRepository, EligibilityRecord

NOW = datetime(2026, 12, 8, tzinfo=UTC)
REFERENCE = "2026-11-24"


def build_record(channel_id: str, status: str = "PASSED", version: str = "1.1.0", stage: str = "MEASURED", metrics: dict[str, object] | None = None) -> EligibilityRecord:
    return EligibilityRecord(channel_id, version, REFERENCE, NOW.isoformat(), stage, status, [], [], {}, metrics or ChannelMetrics(20000, False, False).to_json_dict(), asdict(build_channel(channel_id)))


def test_roster_csv_keeps_source_verbatim_and_legacy_label(tmp_path: Path) -> None:
    path = tmp_path / "Roster.csv"
    path.write_text("channel_id,source,note\nUCa,roster:hololive,\n", encoding="utf-8")
    assert [(c.channel_id, c.discovery_source) for c in CsvCandidateSource(path).discover()] == [("UCa", "roster:hololive")]
    path.write_text("channel_id,source_label,note\nUCc,agency,memo\n", encoding="utf-8")
    assert [c.discovery_source for c in CsvCandidateSource(path).discover()] == ["csv:agency"]


def test_roster_source_is_recorded_in_discoveries(tmp_path: Path) -> None:
    repository = CatalogRepository(tmp_path / "Catalog.sqlite")
    repository.add_discovery("UCa", "search", "v1", "t", NOW)
    repository.add_discovery("UCa", "roster:hololive", "csv", "", NOW)
    (candidate,) = repository.list_candidates()
    assert candidate.primary_source == "search" and candidate.sources == ["search", "roster:hololive"]


def test_chapman_estimate_matches_formula() -> None:
    estimate = CoverageEstimator.compute(100, 50, 25, 125)
    assert estimate.population_estimate == pytest.approx(101 * 51 / 26 - 1)
    assert estimate.search_coverage == pytest.approx(100 / estimate.population_estimate)
    assert estimate.is_reliable and estimate.interval_95[0] >= 125


def test_estimate_counts_only_passed_channels_by_source() -> None:
    records = [build_record("A"), build_record("B"), build_record("C"), build_record("D", status="FAILED")]
    candidates = [CandidateRecord("A", "search", ["search", "roster:x"], []), CandidateRecord("B", "search", ["search"], []), CandidateRecord("C", "roster:x", ["roster:x"], []), CandidateRecord("D", "search", ["search", "roster:x"], [])]
    estimate = CoverageEstimator().estimate(records, candidates)
    assert (estimate.search_count, estimate.roster_count, estimate.both_count, estimate.union_count) == (2, 2, 1, 3)
    assert estimate.population_estimate == pytest.approx(3 * 3 / 2 - 1)


def test_no_overlap_is_flagged_unreliable() -> None:
    assert not CoverageEstimator.compute(5, 5, 0, 10).is_reliable


def test_summary_has_coverage_section_only_with_roster() -> None:
    reporter = CohortReporter(load_policy())
    records = [build_record("A")]
    assert "Coverage" not in reporter.build_summary(records, [CandidateRecord("A", "search", ["search"], [])])
    assert "Coverage" in reporter.build_summary(records, [CandidateRecord("A", "search", ["search", "roster:x"], [])])


def test_carry_over_reuses_measurements_and_applies_new_flag(tmp_path: Path) -> None:
    policy = load_policy()
    repository = CatalogRepository(tmp_path / "Catalog.sqlite")
    measured = ChannelMetrics(20000, False, False, 10, 9, 1.0, 0.9, chat_replay_sample=["a", "b", "c"], chat_replay_available=3, chat_replay_share=1.0, game_card_share=0.0).to_json_dict()
    repository.save_eligibility(build_record("UCmeasured", version="1.0.0", metrics=measured))
    repository.save_eligibility(build_record("UCscreened", status="FAILED", version="1.0.0", stage="SCREENED"))
    rejudger = EligibilityRejudger(policy, repository, build_default_criteria(), ChannelTypeScreener(policy, ChannelTypeReviewBook({})), clock=lambda: NOW)
    assert PolicyCarryOver(policy, repository, rejudger).carry_over("1.0.0", REFERENCE) == 2
    records = {r.channel_id: r for r in repository.iterate_eligibility("1.1.0", REFERENCE)}
    assert records["UCmeasured"].status == "PENDING" and records["UCmeasured"].criteria["C6"]["value"] == "no_game_card"
    assert records["UCscreened"].status == "FAILED"
    # a second run copies nothing, and the 1.0.0 rows stay as they were
    assert PolicyCarryOver(policy, repository, rejudger).carry_over("1.0.0", REFERENCE) == 0
    assert {r.status for r in repository.iterate_eligibility("1.0.0", REFERENCE)} == {"PASSED", "FAILED"}
