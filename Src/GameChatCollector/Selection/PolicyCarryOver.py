"""Copies the measurements of an earlier policy version into the current one, so a policy change does not repeat paid measurement."""

from __future__ import annotations

from dataclasses import replace

from GameChatCollector.Selection.ChannelEligibilityEvaluator import EvaluationStage
from GameChatCollector.Selection.ChannelMetrics import ChannelMetrics
from GameChatCollector.Selection.ChannelPolicy import ChannelPolicy
from GameChatCollector.Selection.EligibilityRejudger import EligibilityRejudger
from GameChatCollector.Storage.CatalogRepository import CatalogRepository


class PolicyCarryOver:
    """Valid only when the window, classification, screening and C1-C5 settings are unchanged between the versions."""

    def __init__(self, policy: ChannelPolicy, repository: CatalogRepository, rejudger: EligibilityRejudger) -> None:
        """Creates the carry-over for the current policy."""
        self._policy = policy
        self._repository = repository
        self._rejudger = rejudger

    def carry_over(self, from_version: str, reference_date: str) -> int:
        """Re-judges every evaluation of from_version under the current policy; returns how many were copied.

        Args:
            from_version: The earlier policy version whose rows are reused.
            reference_date: Reference date of both cohorts.
        """
        version = self._policy.policy_version
        done = self._repository.list_evaluated_channel_ids(version, reference_date)
        copied = 0
        for record in list(self._repository.iterate_eligibility(from_version, reference_date)):
            if record.channel_id in done:
                continue
            moved = replace(record, policy_version=version)
            if record.stage == EvaluationStage.MEASURED:
                self._rejudger.rejudge(moved, ChannelMetrics.from_json_dict(record.metrics))
            else:
                self._repository.save_eligibility(moved)
            copied += 1
        return copied
