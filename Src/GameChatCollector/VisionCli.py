"""CLI commands of the vision stages: `collect frames`, `vision submit` and `vision poll` (Docs/Vision.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

import typer

from GameChatCollector.CliContext import Context
from GameChatCollector.CollectionCli import MaxOption, collect_app
from GameChatCollector.VisionWiring import build_cost_tracker, build_frame_collector, build_vision_stage

vision_app = typer.Typer(help="Vision stage 7: classify frames with OpenAI (paid; budgets in .env).", no_args_is_help=True)


def echo_budget(context: Context) -> None:
    """Prints the remaining vision budget."""
    tracker = build_cost_tracker(context)
    typer.echo(f"budget_remaining_usd={tracker.remaining(datetime.now(UTC)):.4f} spent_total_usd={context.vision.get_total_spend():.4f}")


@collect_app.command("frames")
def collect_frames(max_videos: MaxOption = 5) -> None:
    """Extracts the planned still frames of finished videos (shortest first; about 10 s per frame, no API key needed)."""
    report = build_frame_collector(Context()).collect(max_videos)
    typer.echo(f"videos={report.videos} frames={report.frames} failed={report.failed}")


@vision_app.command("submit")
def submit_vision(
    max_videos: MaxOption = 20,
    sync: Annotated[bool, typer.Option("--sync", help="Call the API frame by frame at full price instead of the Batch API (for small runs).")] = False,
) -> None:
    """Classifies the frames of up to --max-videos videos, refusing work that would exceed a budget."""
    context = Context()
    report = build_vision_stage(context).submit(max_videos, sync)
    typer.echo(f"videos={report.videos} frames={report.frames} estimated_usd={report.estimated_usd:.4f} batches={report.batches} failed={report.failed} budget_exhausted={report.is_budget_exhausted}")
    echo_budget(context)


@vision_app.command("poll")
def poll_vision() -> None:
    """Imports the results of finished Batch API jobs."""
    context = Context()
    report = build_vision_stage(context).poll()
    typer.echo(f"imported_batches={report.imported_batches} judgments={report.judgments} running={report.running_batches} failed={report.failed_batches}")
    echo_budget(context)


def register_vision_commands(app: typer.Typer) -> None:
    """Adds `collector vision` and `collector collect frames` to the root CLI."""
    app.add_typer(vision_app, name="vision")
