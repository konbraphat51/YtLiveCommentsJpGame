"""CLI command `collector daemon`: wires the pipeline stages into a DaemonLoop that runs until stopped."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import FrameType
from typing import Annotated

import typer

from GameChatCollector.CliContext import Context
from GameChatCollector.CollectionCli import build_discoverer
from GameChatCollector.Operations.BlockProbe import BlockProbe
from GameChatCollector.Operations.DaemonLoop import LOGGER, DaemonLoop, DaemonStage, StageOutcome
from GameChatCollector.Operations.PriorityRules import OperationalPriorityRule
from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Operations.StartupCleaner import StartupCleaner
from GameChatCollector.Sources.ChatSources import ReplayChatSource
from GameChatCollector.Sources.WatchPageScraper import WatchPageScraper
from GameChatCollector.Stages.ChatCollector import SCRATCH_DIR_NAME, ChatCollector
from GameChatCollector.Stages.ChatNormalizer import ChatNormalizer
from GameChatCollector.Stages.MetadataCollector import MetadataCollector
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor
from GameChatCollector.Ui.TrayIndicator import TrayIndicator
from GameChatCollector.Ui.UiText import UiText
from GameChatCollector.VisionWiring import build_frame_collector, build_vision_stage

# History depth that no channel reaches: backfill in daemon mode is bounded only by quota and by YouTube's own history
UNBOUNDED_SLICES = 10_000
LOG_BYTES = 5_000_000
LOG_BACKUPS = 5
# frames of a typical stream (3 per 30 minutes over about 5 hours); below this the vision budget is treated as spent
MIN_AFFORDABLE_FRAMES = 30
# videos whose comments are downloaded per cycle; a few minutes of sequential Data API calls
COMMENT_VIDEOS = 300
# stops the running daemon (gracefully, then by force) and starts the Task Scheduler task again
RESTART_SCRIPT = Path(__file__).resolve().parents[2] / "Scripts" / "RestartCollector.ps1"


def wait_for_stop(stop_event: threading.Event, seconds: float) -> bool:
    """Sleeps in one-second slices so that Ctrl+C is noticed promptly; returns True if a stop was requested."""
    end = time.monotonic() + seconds
    while (remaining := end - time.monotonic()) > 0:
        if stop_event.wait(min(1.0, remaining)):
            return True
    return stop_event.is_set()


def configure_logging(log_path: Path) -> None:
    """Logs to a rotating file at log_path, and to the console when there is one (not under uvw)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = [RotatingFileHandler(log_path, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(formatter)
        LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def build_stages(context: Context, stop_event: threading.Event, chat_workers: int, chat_videos: int, backfill_channels: int, frame_videos: int = 5, vision_videos: int = 20) -> list[DaemonStage]:
    """Creates the daemon stages in pipeline order, each reusing the one-shot stage classes."""
    quota = context.quota
    discoverer = build_discoverer(context, needs_api=True)
    rule = OperationalPriorityRule(quota.priority, context.policy.hash_salt)
    metadata = MetadataCollector(context.collection, context.build_client(), WatchPageScraper(), context.raw_store, rule, quota.priority.grace_hours, context.policy.classification.game_category_ids, window=context.window, youtube_budget=context.youtube_budget)
    chat = ChatCollector(context.collection, ReplayChatSource(), context.raw_store, window=context.window, youtube_budget=context.youtube_budget, scratch_dir=context.settings.data_dir / SCRATCH_DIR_NAME)
    normalizer = ChatNormalizer(context.collection, context.settings.normalized_messages_dir, AuthorPseudonymizer(context.settings.require_author_secret()), TextFeatureExtractor(), raw_store=context.raw_store)
    attribution = context.build_attribution_stage()
    chat_probe = BlockProbe()

    def discover() -> StageOutcome:
        report = discoverer.discover_recent(10_000)
        return StageOutcome(f"channels={report.channels_checked} new_videos={report.new_videos} failed={report.failed_channels}")

    def backfill() -> StageOutcome:
        if context.budget.remaining(Lane.L2_BACKFILL, datetime.now(UTC)) <= 0:
            return StageOutcome("no L2 quota left", is_budget_exhausted=True)
        report = discoverer.backfill(backfill_channels, UNBOUNDED_SLICES)
        return StageOutcome(f"channels={report.channels_checked} new_videos={report.new_videos}", report.is_budget_exhausted)

    def collect_metadata() -> StageOutcome:
        # read watch pages only until two chat batches are ready
        report = metadata.collect(500, ready_target=2 * chat_videos)
        return StageOutcome(f"api_videos={report.api_videos} watch_pages={report.watch_pages} throttled={report.is_throttled} states={report.states}", report.is_budget_exhausted, report.is_blocked)

    def collect_chat() -> StageOutcome:
        report = chat_probe.collect(lambda videos, workers: chat.collect(videos, workers, stop_event.is_set), chat_videos, chat_workers)
        has_more = not (report.is_blocked or report.is_throttled) and chat.has_ready_work()
        summary = f"fetched={report.fetched} unavailable={report.unavailable} failed={report.failed} blocked={report.is_blocked} throttled={report.is_throttled} budget_left={context.youtube_budget.remaining()}"
        return StageOutcome(summary, is_blocked=report.is_blocked, has_more_work=has_more)

    def normalize() -> StageOutcome:
        report = normalizer.normalize_pending(max(100, chat_videos))
        return StageOutcome(f"videos={report.videos} messages={report.messages} failed={report.failed}")

    token_count_day: list[date] = []

    def attribute() -> StageOutcome:
        # the unresolved-token count reads every finished video and only guides alias curation, so once a day is enough
        today = datetime.now(UTC).date()
        is_token_count = today not in token_count_day
        report = attribution.attribute(False, is_token_count=is_token_count)
        token_count_day[:] = [today]
        return StageOutcome(f"videos={report.videos} games={report.games}")

    # RSS only lists recent uploads, so it is useless once the collection window has ended
    stages = [DaemonStage("discover", discover)] if context.window.accepts_new_uploads(datetime.now(UTC)) else []
    if not stages:
        LOGGER.info("discover disabled: the collection window ended at %s", context.window.end)
    stages += [
        DaemonStage("backfill", backfill),
        DaemonStage("metadata", collect_metadata),
        DaemonStage("chat", collect_chat),
        DaemonStage("normalize", normalize),
    ]
    # the vision stages spend money, so they run only when the OpenAI key is configured
    if context.settings.openai_api_key is not None:
        stages += build_vision_stages(context, stop_event, frame_videos, vision_videos, paused_while_blocked="chat")
    # last, because a batch takes minutes and is the least urgent work
    comment_stages = build_comment_stages(context, stop_event) if context.comment_settings.is_enabled else []
    return [*stages, DaemonStage("attribute", attribute), *comment_stages]


def build_comment_stages(context: Context, stop_event: threading.Event) -> list[DaemonStage]:
    """Creates the stages that download and normalize post-stream comments (Data API only, so a YouTube block does not pause them)."""
    collector = context.build_comment_collector()
    normalizer = context.build_comment_normalizer()

    def collect_comments() -> StageOutcome:
        report = collector.collect(COMMENT_VIDEOS, stop_event.is_set)
        summary = f"fetched={report.fetched} disabled={report.disabled} unavailable={report.unavailable} failed={report.failed} reserve_reached={report.is_reserve_reached} interrupted={report.is_interrupted}"
        return StageOutcome(summary, report.is_budget_exhausted)

    def normalize_comments() -> StageOutcome:
        report = normalizer.normalize_pending(COMMENT_VIDEOS)
        return StageOutcome(f"videos={report.videos} comments={report.comments} failed={report.failed}")

    return [DaemonStage("comments", collect_comments), DaemonStage("normalize_comments", normalize_comments)]


def build_vision_stages(context: Context, stop_event: threading.Event, frame_videos: int, vision_videos: int, paused_while_blocked: str | None = None) -> list[DaemonStage]:
    """Creates the frame stage and the batch submit and poll stages (the budgets of CostTracker apply).

    Args:
        paused_while_blocked: Stage whose YouTube block also pauses frame downloads (same source and network).
    """
    frames = build_frame_collector(context)
    vision = build_vision_stage(context)

    def collect_frames() -> StageOutcome:
        # frames beyond what the vision budget can judge would only spend YouTube budget that chat could use
        affordable = vision.count_affordable_new_frames()
        if affordable < MIN_AFFORDABLE_FRAMES:
            return StageOutcome(f"skipped: the vision budget affords only {affordable} more frames")
        report = frames.collect(frame_videos, stop_event.is_set, max_frames=affordable)
        return StageOutcome(f"videos={report.videos} frames={report.frames} failed={report.failed} affordable={affordable} throttled={report.is_throttled}")

    def submit_vision() -> StageOutcome:
        report = vision.submit(vision_videos, is_sync=False)
        return StageOutcome(f"videos={report.videos} frames={report.frames} estimated_usd={report.estimated_usd:.4f} batches={report.batches}", report.is_budget_exhausted)

    def poll_vision() -> StageOutcome:
        report = vision.poll()
        return StageOutcome(f"imported_batches={report.imported_batches} judgments={report.judgments} running={report.running_batches} failed={report.failed_batches}")

    return [DaemonStage("frames", collect_frames, paused_while_blocked), DaemonStage("vision_submit", submit_vision), DaemonStage("vision_poll", poll_vision)]


def run_daemon(
    interval_seconds: Annotated[int, typer.Option(help="Sleep between cycles.")] = 300,
    chat_workers: Annotated[int, typer.Option(help="Parallel chat downloads (the catalog is written from the main thread only).")] = 2,
    chat_videos: Annotated[int, typer.Option(help="Videos whose chat is downloaded per cycle (also capped by Config/YouTubeBudget.yaml).")] = 100,
    backfill_channels: Annotated[int, typer.Option(help="Channels backfilled per cycle (lane L2).")] = 50,
    frame_videos: Annotated[int, typer.Option(help="Videos whose frames are extracted per cycle (only with OPENAI_API_KEY).")] = 5,
    vision_videos: Annotated[int, typer.Option(help="Videos submitted to the vision Batch API per cycle (only with OPENAI_API_KEY).")] = 20,
    max_hours: Annotated[float | None, typer.Option(help="Stop after this many hours (default: run until Ctrl+C).")] = None,
    tray: Annotated[bool, typer.Option(help="Show a system-tray icon with the collection state and a Stop item.")] = True,
) -> None:
    """Runs discover, backfill, metadata, chat, normalize, (frames and vision if OPENAI_API_KEY is set) and attribute in cycles until Ctrl+C, the tray Stop item or --max-hours."""
    context = Context()
    log_path = context.settings.data_dir / "Logs" / "Daemon.log"
    configure_logging(log_path)
    start_cleanup(StartupCleaner(context.settings.data_dir))
    stop_event = threading.Event()
    indicator = start_tray(context, log_path, stop_event) if tray else None
    observer = indicator.update if indicator else None
    loop = DaemonLoop(build_stages(context, stop_event, chat_workers, chat_videos, backfill_channels, frame_videos, vision_videos), interval_seconds, lambda seconds: wait_for_stop(stop_event, seconds), max_hours, observer=observer)

    def forward_stop() -> None:
        """Passes a stop from the tray to the loop, so it also ends between stages, not only while waiting."""
        stop_event.wait()
        loop.request_stop()

    threading.Thread(target=forward_stop, daemon=True).start()

    def request_stop(signal_number: int, frame: FrameType | None) -> None:
        """Finishes the current stage, then exits; a second Ctrl+C aborts immediately."""
        LOGGER.info("stop requested; finishing the current stage (press Ctrl+C again to abort)")
        stop_event.set()
        loop.request_stop()
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    signal.signal(signal.SIGINT, request_stop)
    try:
        loop.run()
    finally:
        if indicator is not None:
            indicator.close()


def start_cleanup(cleaner: StartupCleaner) -> threading.Thread:
    """Runs cleaner in the background, because searching all of Data/ can take most of an hour on a USB disk."""

    def clean() -> None:
        try:
            report = cleaner.clean()
        except OSError:
            LOGGER.exception("startup cleanup failed; leftovers stay until the next start")
            return
        LOGGER.info("startup cleanup: partial_files=%d clips=%d scratch_dirs=%d", report.partial_files, report.clips, report.scratch_dirs)

    thread = threading.Thread(target=clean, name="startup-cleanup", daemon=True)
    thread.start()
    return thread


def build_restart_command(script: Path) -> list[str]:
    """Returns the hidden PowerShell command line that runs the restart script."""
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script)]


def launch_restart(script: Path) -> None:
    """Starts the restart script detached, so that it outlives this process when it stops the daemon."""
    command = build_restart_command(script)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    try:
        # leave the Task Scheduler job, which ends together with the daemon
        subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, close_fds=True)
    except OSError:
        subprocess.Popen(command, creationflags=flags, close_fds=True)


def start_tray(context: Context, log_path: Path, stop_event: threading.Event) -> TrayIndicator | None:
    """Shows the tray icon; returns None (and logs why) where no tray is available."""

    def stop_from_tray() -> None:
        LOGGER.info("stop requested from the tray; finishing the current stage")
        stop_event.set()

    def restart_from_tray() -> None:
        LOGGER.info("restart requested from the tray; stopping, then starting task again")
        try:
            launch_restart(RESTART_SCRIPT)
        except OSError:
            LOGGER.exception("restart script could not be started; the daemon keeps running")
            return
        stop_event.set()

    # the restart goes through Task Scheduler and PowerShell, so it exists only on Windows
    on_restart = restart_from_tray if os.name == "nt" and RESTART_SCRIPT.exists() else None
    try:
        indicator = TrayIndicator(UiText(context.settings.ui_language), log_path, stop_from_tray, on_restart)
        indicator.start()
    except Exception:
        LOGGER.exception("tray icon unavailable; continuing without it")
        return None
    return indicator


def register_daemon_command(app: typer.Typer) -> None:
    """Adds `collector daemon` to the root CLI."""
    app.command("daemon")(run_daemon)
