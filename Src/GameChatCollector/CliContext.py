"""Shared wiring of settings, configuration and services for CLI commands."""

from __future__ import annotations

from GameChatCollector.Attribution.EvidenceExtractors import VisionEvidenceExtractor
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Operations.QuotaBudget import QuotaBudget
from GameChatCollector.Operations.QuotaSettings import QuotaSettings
from GameChatCollector.Operations.YouTubeBudget import YouTubeRequestBudget
from GameChatCollector.Selection.ChannelPolicy import ChannelPolicy
from GameChatCollector.Selection.ChannelTypeScreener import ChannelTypeReviewBook, ChannelTypeScreener
from GameChatCollector.Selection.EligibilityCriteria import build_default_criteria
from GameChatCollector.Selection.EligibilityRejudger import EligibilityRejudger
from GameChatCollector.Selection.PolicyCarryOver import PolicyCarryOver
from GameChatCollector.Settings import Settings
from GameChatCollector.Sources.YouTubeApiClient import YouTubeApiClient
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.RawStore import RawStore
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.BinAggregator import BinAggregator
from GameChatCollector.Vision.VisionPrompt import PROMPT_VERSION


class Context:
    """Wires settings, configuration and services for one command."""

    def __init__(self, profile: str | None = None) -> None:
        """Loads settings and configuration files."""
        self.settings = Settings()
        config = self.settings.config_dir
        self.policy = ChannelPolicy.load(config / "ChannelPolicy.yaml")
        self.quota = QuotaSettings.load(config / "ApiQuota.yaml")
        self.window = CollectionWindow.load(config / "CollectionWindow.yaml")
        # one budget per process, so every stage and worker thread draws from the same hourly cap
        self.youtube_budget = YouTubeRequestBudget.load(config / "YouTubeBudget.yaml")
        self.repository = CatalogRepository(self.settings.catalog_path)
        self.budget = QuotaBudget(self.quota, self.repository, profile)
        self.collection = CollectionRepository(self.settings.catalog_path)
        self.attribution = AttributionRepository(self.settings.catalog_path)
        self.raw_store = RawStore(self.settings.raw_dir)
        self.vision = VisionRepository(self.settings.catalog_path)

    def build_screener(self) -> ChannelTypeScreener:
        """Creates the C6 screener with the current review log."""
        return ChannelTypeScreener(self.policy, ChannelTypeReviewBook.load(self.settings.config_dir / "ChannelTypeReviews.csv"))

    def build_rejudger(self) -> EligibilityRejudger:
        """Creates the offline rejudger."""
        return EligibilityRejudger(self.policy, self.repository, build_default_criteria(), self.build_screener())

    def build_carry_over(self) -> PolicyCarryOver:
        """Creates the carry-over of earlier measurements."""
        return PolicyCarryOver(self.policy, self.repository, self.build_rejudger())

    def build_client(self) -> YouTubeApiClient:
        """Creates the Data API client (requires the API key)."""
        return YouTubeApiClient(self.settings.require_api_key(), self.budget, self.quota, self.raw_store)

    def build_attribution_stage(self) -> AttributionStage:
        """Creates the attribution stage with the stored vision judgments as evidence (free, offline)."""
        settings = self.settings
        extractor = VisionEvidenceExtractor(self.vision, BinAggregator(settings.vision_bin_ms), settings.openai_vision_model, PROMPT_VERSION)
        return AttributionStage(self.collection, self.attribution, settings.config_dir, vision_extractor=extractor)
