"""Tests of the curated candidate CSV and of the policy carry-over."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from Factories import build_channel, load_policy
from GameChatCollector.Selection.CandidateSources import CsvCandidateSource
from GameChatCollector.Selection.ChannelMetrics import ChannelMetrics
from GameChatCollector.Selection.ChannelTypeScreener import ChannelTypeReviewBook, ChannelTypeScreener
from GameChatCollector.Selection.EligibilityCriteria import build_default_criteria
from GameChatCollector.Selection.EligibilityRejudger import EligibilityRejudger
from GameChatCollector.Selection.PolicyCarryOver import PolicyCarryOver
from GameChatCollector.Storage.CatalogRepository import CatalogRepository, EligibilityRecord

NOW = datetime(2026, 12, 8, tzinfo=UTC)
REFERENCE = "2026-11-24"


def build_record(channel_id: str, status: str = "PASSED", version: str = "1.1.0", stage: str = "MEASURED", metrics: dict[str, object] | None = None) -> EligibilityRecord:
    return EligibilityRecord(channel_id, version, REFERENCE, NOW.isoformat(), stage, status, [], [], {}, metrics or ChannelMetrics(20000, False, False).to_json_dict(), asdict(build_channel(channel_id)))


def test_candidate_csv_rows_get_csv_source(tmp_path: Path) -> None:
    path = tmp_path / "ChannelCandidates.csv"
    path.write_text("channel_id,source_label,note\nUCc,agency,memo\n", encoding="utf-8")
    assert [(c.channel_id, c.discovery_source) for c in CsvCandidateSource(path).discover()] == [("UCc", "csv:agency")]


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
