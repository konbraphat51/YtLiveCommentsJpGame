"""CLI command `collector daemon`: wires the pipeline stages into a DaemonLoop that runs until stopped."""

from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import FrameType
from typing import Annotated

import typer

from GameChatCollector.CliContext import Context
from GameChatCollector.CollectionCli import build_discoverer
from GameChatCollector.Operations.DaemonLoop import LOGGER, DaemonLoop, DaemonStage, StageOutcome
from GameChatCollector.Operations.PriorityRules import OperationalPriorityRule
from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Sources.ChatSources import ReplayChatSource
from GameChatCollector.Sources.WatchPageScraper import WatchPageScraper
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Stages.ChatCollector import ChatCollector
from GameChatCollector.Stages.ChatNormalizer import ChatNormalizer
from GameChatCollector.Stages.MetadataCollector import MetadataCollector
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor

# History depth that no channel reaches: backfill in daemon mode is bounded only by quota and by YouTube's own history
UNBOUNDED_SLICES = 10_000
LOG_BYTES = 5_000_000
LOG_BACKUPS = 5


def wait_for_stop(stop_event: threading.Event, seconds: float) -> bool:
    """Sleeps in one-second slices so that Ctrl+C is noticed promptly; returns True if a stop was requested."""
    end = time.monotonic() + seconds
    while (remaining := end - time.monotonic()) > 0:
        if stop_event.wait(min(1.0, remaining)):
            return True
    return stop_event.is_set()


def configure_logging(log_dir: Path) -> None:
    """Logs to the console and to a rotating file Daemon.log under log_dir."""
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler(), RotatingFileHandler(log_dir / "Daemon.log", maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")]
    for handler in handlers:
        handler.setFormatter(formatter)
        LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def build_stages(context: Context, stop_event: threading.Event, chat_workers: int, chat_videos: int, backfill_channels: int) -> list[DaemonStage]:
    """Creates the daemon stages in pipeline order, each reusing the one-shot stage classes."""
    quota = context.quota
    discoverer = build_discoverer(context, needs_api=True)
    rule = OperationalPriorityRule(quota.priority, context.policy.hash_salt)
    metadata = MetadataCollector(context.collection, context.build_client(), WatchPageScraper(), context.raw_store, rule, quota.priority.grace_hours, context.policy.classification.game_category_ids)
    chat = ChatCollector(context.collection, ReplayChatSource(), context.raw_store)
    normalizer = ChatNormalizer(context.collection, context.settings.normalized_messages_dir, AuthorPseudonymizer(context.settings.require_author_secret()), TextFeatureExtractor())
    attribution = AttributionStage(context.collection, context.attribution, context.settings.config_dir)

    def discover() -> StageOutcome:
        report = discoverer.discover_recent(10_000)
        return StageOutcome(f"channels={report.channels_checked} new_videos={report.new_videos} failed={report.failed_channels}")

    def backfill() -> StageOutcome:
        if context.budget.remaining(Lane.L2_BACKFILL, datetime.now(UTC)) <= 0:
            return StageOutcome("no L2 quota left", is_budget_exhausted=True)
        report = discoverer.backfill(backfill_channels, UNBOUNDED_SLICES)
        return StageOutcome(f"channels={report.channels_checked} new_videos={report.new_videos}", report.is_budget_exhausted)

    def collect_metadata() -> StageOutcome:
        report = metadata.collect(500)
        return StageOutcome(f"api_videos={report.api_videos} watch_pages={report.watch_pages} states={report.states}", report.is_budget_exhausted, report.is_blocked)

    def collect_chat() -> StageOutcome:
        report = chat.collect(chat_videos, chat_workers, stop_event.is_set)
        return StageOutcome(f"fetched={report.fetched} unavailable={report.unavailable} failed={report.failed}")

    def normalize() -> StageOutcome:
        report = normalizer.normalize_pending(100)
        return StageOutcome(f"videos={report.videos} messages={report.messages} failed={report.failed}")

    def attribute() -> StageOutcome:
        report = attribution.attribute(False)
        return StageOutcome(f"videos={report.videos} games={report.games}")

    return [
        DaemonStage("discover", discover),
        DaemonStage("backfill", backfill),
        DaemonStage("metadata", collect_metadata),
        DaemonStage("chat", collect_chat),
        DaemonStage("normalize", normalize),
        DaemonStage("attribute", attribute),
    ]


def run_daemon(
    interval_seconds: Annotated[int, typer.Option(help="Sleep between cycles.")] = 300,
    chat_workers: Annotated[int, typer.Option(help="Parallel chat downloads (the catalog is written from the main thread only).")] = 2,
    chat_videos: Annotated[int, typer.Option(help="Videos whose chat is downloaded per cycle.")] = 20,
    backfill_channels: Annotated[int, typer.Option(help="Channels backfilled per cycle (lane L2).")] = 50,
    max_hours: Annotated[float | None, typer.Option(help="Stop after this many hours (default: run until Ctrl+C).")] = None,
) -> None:
    """Runs discover, backfill, metadata, chat, normalize and attribute in cycles until Ctrl+C or --max-hours."""
    context = Context()
    configure_logging(context.settings.data_dir / "Logs")
    stop_event = threading.Event()
    loop = DaemonLoop(build_stages(context, stop_event, chat_workers, chat_videos, backfill_channels), interval_seconds, lambda seconds: wait_for_stop(stop_event, seconds), max_hours)

    def request_stop(signal_number: int, frame: FrameType | None) -> None:
        """Finishes the current stage, then exits; a second Ctrl+C aborts immediately."""
        LOGGER.info("stop requested; finishing the current stage (press Ctrl+C again to abort)")
        stop_event.set()
        loop.request_stop()
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    signal.signal(signal.SIGINT, request_stop)
    loop.run()


def register_daemon_command(app: typer.Typer) -> None:
    """Adds `collector daemon` to the root CLI."""
    app.command("daemon")(run_daemon)
