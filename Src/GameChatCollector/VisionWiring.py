"""Builds the frame and vision stages from a Context (shared by the CLI commands and the daemon)."""

from __future__ import annotations

from GameChatCollector.Attribution.EvidenceExtractors import ChapterEvidenceExtractor, TitleEvidenceExtractor
from GameChatCollector.Attribution.GameResolver import GameResolver
from GameChatCollector.CliContext import Context
from GameChatCollector.Domain.Video import Video
from GameChatCollector.Stages.FrameCollector import FrameCollector
from GameChatCollector.Stages.VisionClassificationStage import VisionClassificationStage
from GameChatCollector.Vision.CandidateBuilder import CandidateBuilder
from GameChatCollector.Vision.CostTracker import CostTracker, PriceTable
from GameChatCollector.Vision.FrameSampler import FfmpegFrameSampler, FrameSampler
from GameChatCollector.Vision.OpenAiClient import OpenAiClient
from GameChatCollector.Vision.VideoSelector import FINISHED_STATES, VisionVideoSelector
from GameChatCollector.Vision.VisionClassifier import OpenAiVisionClassifier


def build_selector(context: Context) -> VisionVideoSelector:
    """Creates the video selector; the alias dictionary is only loaded if the run policy needs chapters."""
    resolver: list[GameResolver] = []

    def has_game_chapters(video: Video) -> bool:
        if not resolver:
            resolver.append(context.build_attribution_stage().learn_games())
        return bool(ChapterEvidenceExtractor(resolver[0]).extract(video))

    return VisionVideoSelector(context.collection, context.settings.vision_run_policy, has_game_chapters, context.window)


def build_frame_collector(context: Context, sampler: FrameSampler | None = None) -> FrameCollector:
    """Creates the frame stage (needs ffmpeg and yt-dlp on the machine, no API key)."""
    settings = context.settings
    return FrameCollector(context.collection, context.vision, build_selector(context), sampler or FfmpegFrameSampler(), settings.frames_dir, settings.vision_bin_ms, settings.vision_frames_per_bin, youtube_budget=context.youtube_budget)


def build_cost_tracker(context: Context) -> CostTracker:
    """Creates the cost tracker from Config/VisionPrices.yaml and the budget settings."""
    settings = context.settings
    return CostTracker(PriceTable.load(settings.config_dir / "VisionPrices.yaml"), context.vision, settings.openai_vision_model, settings.vision_daily_budget_usd, settings.vision_total_budget_usd)


def build_vision_stage(context: Context) -> VisionClassificationStage:
    """Creates the classification stage (needs OPENAI_API_KEY)."""
    settings = context.settings
    classifier = OpenAiVisionClassifier(OpenAiClient.create(settings.require_openai_key()), settings.openai_vision_model, settings.frames_dir)

    def build_candidates() -> CandidateBuilder:
        resolver = context.build_attribution_stage().learn_games()
        title_extractor, chapter_extractor = TitleEvidenceExtractor(resolver), ChapterEvidenceExtractor(resolver)

        def resolve_games(video: Video) -> list[str]:
            return [e.game_id for e in [*chapter_extractor.extract(video), *title_extractor.extract(video)] if e.game_id]

        return CandidateBuilder({g.game_id: g.canonical_title_ja for g in resolver.games}, context.collection.list_videos(FINISHED_STATES), resolve_games)

    return VisionClassificationStage(context.vision, build_selector(context), classifier, build_candidates, build_cost_tracker(context), settings.openai_vision_model)
