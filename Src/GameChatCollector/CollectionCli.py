"""CLI commands of the collection pipeline: collect (stages 2-5), attribute, export, query and run."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from GameChatCollector.CliContext import Context
from GameChatCollector.Operations.PriorityRules import BackfillPriorityRule, OperationalPriorityRule
from GameChatCollector.Operations.RateLimiter import RateLimiter
from GameChatCollector.Query.DatasetQuery import DatasetQuery, load_preset
from GameChatCollector.Sources.ChatSources import ReplayChatSource
from GameChatCollector.Sources.RssClient import RssClient
from GameChatCollector.Sources.WatchPageScraper import WatchPageScraper
from GameChatCollector.Stages.ChatCollector import SCRATCH_DIR_NAME, ChatCollector
from GameChatCollector.Stages.ChatNormalizer import ChatNormalizer
from GameChatCollector.Stages.DatasetExporter import DatasetExporter
from GameChatCollector.Stages.MetadataCollector import MetadataCollector
from GameChatCollector.Stages.StreamDiscoverer import StreamDiscoverer
from GameChatCollector.Text.AuthorPseudonymizer import AuthorPseudonymizer
from GameChatCollector.Text.TextFeatureExtractor import TextFeatureExtractor

collect_app = typer.Typer(help="Collection stages 2-5 (Docs/SystemDesign.md section 4).", no_args_is_help=True)

MaxOption = Annotated[int, typer.Option(help="Maximum items to process in this run.")]


def build_discoverer(context: Context, needs_api: bool) -> StreamDiscoverer:
    """Creates the discovery stage."""
    client = context.build_client() if needs_api else None
    rule = BackfillPriorityRule(context.quota.priority, context.policy.hash_salt)
    return StreamDiscoverer(context.collection, RssClient(RateLimiter()), client, rule, context.quota.priority.backfill_slice_days, context.policy.classification.game_category_ids, window=context.window)


@collect_app.command("discover")
def discover_streams(max_channels: MaxOption = 300) -> None:
    """Reads the RSS feeds of active cohort channels (no quota) and registers new uploads."""
    report = build_discoverer(Context(), needs_api=False).discover_recent(max_channels)
    typer.echo(f"channels={report.channels_checked} new_videos={report.new_videos} failed={report.failed_channels}")


@collect_app.command("backfill")
def backfill_streams(max_channels: MaxOption = 50, max_slices: Annotated[int, typer.Option(help="History depth in slices (slice length: backfill_slice_days).")] = 6) -> None:
    """Registers past uploads slice by slice, round-robin over channels (lane L2)."""
    report = build_discoverer(Context(), needs_api=True).backfill(max_channels, max_slices)
    typer.echo(f"channels={report.channels_checked} new_videos={report.new_videos} budget_exhausted={report.is_budget_exhausted}")


@collect_app.command("metadata")
def collect_metadata(max_videos: MaxOption = 500) -> None:
    """Refreshes video metadata (lanes L1/L2) and reads game cards once streams are final."""
    context = Context()
    rule = OperationalPriorityRule(context.quota.priority, context.policy.hash_salt)
    collector = MetadataCollector(context.collection, context.build_client(), WatchPageScraper(), context.raw_store, rule, context.quota.priority.grace_hours, context.policy.classification.game_category_ids, window=context.window, youtube_budget=context.youtube_budget)
    report = collector.collect(max_videos)
    typer.echo(f"api_videos={report.api_videos} watch_pages={report.watch_pages} budget_exhausted={report.is_budget_exhausted} blocked={report.is_blocked} states={report.states}")


@collect_app.command("chat")
def collect_chat(max_videos: MaxOption = 20) -> None:
    """Downloads the chat replay of finished game streams in the collection window (newest first)."""
    context = Context()
    report = ChatCollector(context.collection, ReplayChatSource(), context.raw_store, window=context.window, youtube_budget=context.youtube_budget, scratch_dir=context.settings.data_dir / SCRATCH_DIR_NAME).collect(max_videos)
    typer.echo(f"fetched={report.fetched} unavailable={report.unavailable} failed={report.failed}")


@collect_app.command("normalize")
def normalize_chat(max_videos: MaxOption = 100) -> None:
    """Writes normalized, pseudonymized message Parquet files."""
    context = Context()
    normalizer = ChatNormalizer(context.collection, context.settings.normalized_messages_dir, AuthorPseudonymizer(context.settings.require_author_secret()), TextFeatureExtractor(), raw_store=context.raw_store)
    report = normalizer.normalize_pending(max_videos)
    typer.echo(f"videos={report.videos} messages={report.messages} failed={report.failed}")


@collect_app.command("comments")
def collect_comments(max_videos: MaxOption = 100) -> None:
    """Downloads the comments posted under collected streams through the Data API (lane L2)."""
    report = Context().build_comment_collector().collect(max_videos)
    typer.echo(f"fetched={report.fetched} disabled={report.disabled} unavailable={report.unavailable} failed={report.failed} reserve_reached={report.is_reserve_reached} budget_exhausted={report.is_budget_exhausted} interrupted={report.is_interrupted}")


@collect_app.command("normalize-comments")
def normalize_comments(max_videos: MaxOption = 1000) -> None:
    """Writes normalized, pseudonymized comment Parquet files (offline)."""
    report = Context().build_comment_normalizer().normalize_pending(max_videos)
    typer.echo(f"videos={report.videos} comments={report.comments} failed={report.failed}")


def attribute_videos(is_all: Annotated[bool, typer.Option("--all", help="Also re-attribute videos that are already ATTRIBUTED.")] = False) -> None:
    """Labels normalized videos with game segments (offline, free)."""
    context = Context()
    report = context.build_attribution_stage().attribute(is_all)
    typer.echo(f"videos={report.videos} games={report.games} segments={report.labels} alias_hash={report.dictionary_hash}")
    for token, count in context.attribution.list_unresolved_tokens(10):
        typer.echo(f"  unresolved: {token} ({count})")


def export_dataset(
    version: Annotated[str | None, typer.Option(help="Directory name under Dataset/ (default vYYYYMMDD).")] = None,
    include_unknown: Annotated[bool, typer.Option(help="Also export messages in UNKNOWN segments.")] = False,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing version.")] = False,
) -> None:
    """Exports every ATTRIBUTED video as a versioned star-schema dataset."""
    context = Context()
    alias_hash = context.build_attribution_stage().learn_games().dictionary_hash
    exporter = DatasetExporter(context.settings.catalog_path, context.settings.normalized_messages_dir, context.settings.normalized_comments_dir, context.settings.dataset_dir, context.settings.config_dir)
    report = exporter.export(version, include_unknown, alias_hash, overwrite)
    typer.echo(f"wrote {report.directory} videos={report.videos} messages={report.messages} comments={report.comments}")


def query_dataset(
    dataset: Annotated[Path, typer.Option(help="Dataset version folder, for example Dataset/v20261207.")],
    out: Annotated[Path, typer.Option(help="Output file (.parquet or .csv).")],
    preset: Annotated[str | None, typer.Option(help="Saved filter Config/Queries/<name>.yaml.")] = None,
    game: Annotated[list[str] | None, typer.Option(help="Game alias or title (repeatable).")] = None,
    game_id: Annotated[list[str] | None, typer.Option(help="Canonical game_id (repeatable).")] = None,
    min_confidence: Annotated[float | None, typer.Option(help="Minimum attribution confidence.")] = None,
    label: Annotated[list[str] | None, typer.Option(help="Segment label: GAME, NON_GAME or UNKNOWN (repeatable).")] = None,
    message_type: Annotated[list[str] | None, typer.Option("--type", help="Message type, for example TEXT or SUPER_CHAT (repeatable).")] = None,
    keyword: Annotated[list[str] | None, typer.Option(help="Substring of the normalized text (repeatable, any).")] = None,
    channel: Annotated[list[str] | None, typer.Option(help="Channel ID (repeatable).")] = None,
    group: Annotated[list[str] | None, typer.Option(help="Channel group (repeatable).")] = None,
    limit: Annotated[int | None, typer.Option(help="Maximum rows.")] = None,
) -> None:
    """Filters an exported dataset by game, comment, channel and time and writes the result with a query manifest."""
    context = Context()
    query = DatasetQuery.open(dataset)
    if preset:
        query = load_preset(context.settings.config_dir / "Queries" / f"{preset}.yaml", query)
    if game or game_id or min_confidence is not None or label:
        query = query.games(aliases=game or [], game_ids=game_id or [], min_confidence=min_confidence, label_types=label or [])
    if message_type or keyword:
        query = query.comments(types=message_type or [], keywords=keyword or [])
    if channel or group:
        query = query.channels(channel_ids=channel or [], groups=group or [])
    if limit:
        query = query.head(limit)
    path = query.write(out)
    typer.echo(f"wrote {path}")


def run_once(max_videos: MaxOption = 20) -> None:
    """Runs one tick of stages 2-5 and 8: RSS discovery, metadata, chat, normalization and attribution."""
    discover_streams(max_channels=300)
    collect_metadata(max_videos=500)
    collect_chat(max_videos=max_videos)
    normalize_chat(max_videos=100)
    attribute_videos(is_all=False)


def register_collection_commands(app: typer.Typer) -> None:
    """Adds the collection commands to the root CLI."""
    app.add_typer(collect_app, name="collect")
    app.command("attribute")(attribute_videos)
    app.command("export")(export_dataset)
    app.command("query")(query_dataset)
    app.command("run")(run_once)
