"""Shared wiring of settings, configuration and services for CLI commands."""

from __future__ import annotations

from GameChatCollector.Attribution.EvidenceExtractors import VisionEvidenceExtractor
from GameChatCollector.Operations.CollectionWindow import CollectionWindow
from GameChatCollector.Operations.CommentCollectionSettings import CommentCollectionSettings
from GameChatCollector.Operations.QuotaBudget import QuotaBudget
from GameChatCollector.Operations.QuotaSettings import QuotaSettings
from GameChatCollector.Operations.YouTubeBudget import YouTubeRequestBudget
from GameChatCollector.Selection.ChannelPolicy import ChannelPolicy
from GameChatCollector.Selection.ChannelTypeScreener import ChannelTypeReviewBook, ChannelTypeScreener
from GameChatCollector.Selection.EligibilityCriteria import build_default_criteria
from GameChatCollector.Selection.EligibilityRejudger import EligibilityRejudger
from GameChatCollector.Selection.PolicyCarryOver import PolicyCarryOver
from GameChatCollector.Settings import Settings
from GameChatCollector.Sources.CommentReader import CommentReader
from GameChatCollector.Sources.YouTubeApiClient import YouTubeApiClient
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Stages.CommentCollector import COMMENT_LANE, CommentCollector
from GameChatCollector.Stages.CommentNormalizer import CommentNormalizer
from GameChatCollector.Storage.AttributionRepository import AttributionRepository
from GameChatCollector.Storage.CatalogRepository import CatalogRepository
from GameChatCollector.Storage.CollectionRepository import CollectionRepository
from GameChatCollector.Storage.CommentRepository import CommentRepository
from GameChatCollector.Storage.RawStore import RawStore
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor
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
        self.comments = CommentRepository(self.settings.catalog_path)
        self.comment_settings = CommentCollectionSettings.load(config / "CommentCollection.yaml")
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

    def build_comment_collector(self) -> CommentCollector:
        """Creates the comment stage (requires the API key)."""
        reader = CommentReader(self.build_client(), COMMENT_LANE, self.comment_settings.max_calls_per_video)
        return CommentCollector(self.collection, self.comments, reader, self.raw_store, self.budget, self.comment_settings, window=self.window)

    def build_comment_normalizer(self) -> CommentNormalizer:
        """Creates the comment normalizer (requires the author-hash secret; offline)."""
        pseudonymizer = AuthorPseudonymizer(self.settings.require_author_secret())
        return CommentNormalizer(self.collection, self.comments, self.raw_store, self.settings.normalized_comments_dir, pseudonymizer, TextFeatureExtractor())

    def build_attribution_stage(self) -> AttributionStage:
        """Creates the attribution stage with the stored vision judgments as evidence (free, offline)."""
        settings = self.settings
        extractor = VisionEvidenceExtractor(self.vision, BinAggregator(settings.vision_bin_ms), settings.openai_vision_model, PROMPT_VERSION)
        return AttributionStage(self.collection, self.attribution, settings.config_dir, vision_extractor=extractor)
