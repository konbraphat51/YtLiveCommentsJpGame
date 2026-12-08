"""Command-line entry point (`collector`)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer

from GameChatCollector.AnnotationCli import register_annotation_commands
from GameChatCollector.CliContext import Context
from GameChatCollector.CollectionCli import register_collection_commands
from GameChatCollector.DaemonCli import register_daemon_command
from GameChatCollector.Operations.PriorityRules import DiscoveryPriorityRule, EligibilityPriorityRule
from GameChatCollector.Operations.QuotaBudget import to_quota_day
from GameChatCollector.Operations.QuotaSettings import Lane
from GameChatCollector.Selection.ApiSearchCandidateSource import ApiSearchCandidateSource
from GameChatCollector.Selection.CandidateSources import CsvCandidateSource
from GameChatCollector.Selection.ChannelEligibilityEvaluator import ChannelEligibilityEvaluator
from GameChatCollector.Selection.ChatReplayChecker import ChatReplayChecker
from GameChatCollector.Selection.CohortActivator import CohortActivator, load_channel_attributes
from GameChatCollector.Selection.CohortReporter import CohortReporter
from GameChatCollector.Selection.CoverageEstimator import CoverageEstimator
from GameChatCollector.Selection.EligibilityCriteria import build_default_criteria
from GameChatCollector.Sources.WatchPageScraper import WatchPageScraper
from GameChatCollector.VisionCli import register_vision_commands

app = typer.Typer(help="GameChatCollector command-line interface.", no_args_is_help=True)
channels_app = typer.Typer(help="Channel selection (Docs/ChannelPolicy.md).", no_args_is_help=True)
app.add_typer(channels_app, name="channels")
register_collection_commands(app)
register_annotation_commands(app)
register_daemon_command(app)
register_vision_commands(app)

ReferenceOption = Annotated[str, typer.Option(help="Reference date YYYY-MM-DD (end of the observation window).")]
ProfileOption = Annotated[str | None, typer.Option(help="Quota lane profile in Config/ApiQuota.yaml (default: active_profile).")]


def import_csv_candidates(context: Context, path: Path, now: datetime) -> int:
    """Records the rows of a candidate CSV with their sources; returns the number of new candidates."""
    return sum(context.repository.add_discovery(c.channel_id, c.discovery_source, "csv", c.evidence_titles[0] if c.evidence_titles else "", now) for c in CsvCandidateSource(path).discover())


@channels_app.command("import-candidates")
def import_candidates(csv_path: Annotated[Path | None, typer.Option("--csv", help="CSV with channel_id,source[,note] rows, e.g. source roster:hololive (default: Config/ChannelCandidates.csv).")] = None) -> None:
    """Adds the channels of a roster CSV as candidates, recording its source (offline, no API calls)."""
    context = Context()
    path = csv_path or context.settings.config_dir / "ChannelCandidates.csv"
    typer.echo(f"new candidates={import_csv_candidates(context, path, datetime.now(UTC))}")


@channels_app.command("carry-over")
def carry_over(reference_date: ReferenceOption, from_version: Annotated[str, typer.Option(help="Earlier policy version whose measurements are reused.")]) -> None:
    """Copies and re-judges the evaluations of an earlier policy version under the current one (offline)."""
    typer.echo(f"carried over {Context().build_carry_over().carry_over(from_version, reference_date)} evaluations")


@channels_app.command("coverage")
def estimate_coverage(reference_date: ReferenceOption) -> None:
    """Prints the capture-recapture estimate of the eligible population from the search and roster sources (offline)."""
    context = Context()
    records = list(context.repository.iterate_eligibility(context.policy.policy_version, reference_date))
    typer.echo("\n".join(CoverageEstimator.format_markdown(CoverageEstimator().estimate(records, context.repository.list_candidates()))))


@channels_app.command("discover")
def discover_channels(reference_date: ReferenceOption, points: Annotated[int, typer.Option(help="Size of the search point plan.")] = 64, max_calls: Annotated[int, typer.Option(help="Maximum search.list calls in this run.")] = 10, profile: ProfileOption = None) -> None:
    """Adds candidates from Config/ChannelCandidates.csv and from the search.list frame (lane L4)."""
    context = Context(profile)
    now = datetime.now(UTC)
    csv_new = import_csv_candidates(context, context.settings.config_dir / "ChannelCandidates.csv", now)
    source = ApiSearchCandidateSource(context.policy, context.build_client(), context.repository, DiscoveryPriorityRule(context.quota.priority, context.policy.hash_salt))
    report = source.discover(date.fromisoformat(reference_date), points, max_calls)
    typer.echo(f"csv new={csv_new}; search points={report.points_searched} videos={report.videos_seen} new={report.new_candidates} budget_exhausted={report.is_budget_exhausted}")


@channels_app.command("evaluate")
def evaluate_channels(reference_date: ReferenceOption, max_candidates: Annotated[int, typer.Option(help="Maximum candidates to evaluate in this run.")] = 200, profile: ProfileOption = None) -> None:
    """Measures candidates not yet evaluated for this policy version and reference date (lane L3)."""
    context = Context(profile)
    evaluator = ChannelEligibilityEvaluator(context.policy, context.build_client(), context.repository, build_default_criteria(), context.build_screener(), EligibilityPriorityRule(context.quota.priority, context.policy.hash_salt))
    report = evaluator.evaluate_pending_candidates(date.fromisoformat(reference_date), max_candidates)
    typer.echo(f"evaluated={report.evaluated} by_status={report.counts_by_status} budget_exhausted={report.is_budget_exhausted}")


@channels_app.command("check-chat")
def check_chat(reference_date: ReferenceOption, max_channels: Annotated[int, typer.Option(help="Maximum candidates to check in this run.")] = 100) -> None:
    """Measures C5 from watch pages (no Data API quota); run it on a network where YouTube serves watch pages."""
    context = Context()
    checker = ChatReplayChecker(context.policy, context.repository, WatchPageScraper(), context.build_rejudger())
    report = checker.check(reference_date, max_channels)
    typer.echo(f"checked={report.checked_channels} pages={report.pages_fetched} blocked={report.is_blocked}")


@channels_app.command("apply-reviews")
def apply_reviews(reference_date: ReferenceOption) -> None:
    """Re-judges stored evaluations after Config/ChannelTypeReviews.csv changes (offline)."""
    changed = Context().build_rejudger().rejudge_all(reference_date)
    typer.echo(f"status changed for {changed} channels")


@channels_app.command("report")
def report_channels(reference_date: ReferenceOption, out: Annotated[Path, typer.Option(help="Output directory.")] = Path("Cohorts")) -> None:
    """Writes ChannelEligibility.csv, Cohort.csv and Summary.md for the policy version and reference date."""
    context = Context()
    records = list(context.repository.iterate_eligibility(context.policy.policy_version, reference_date))
    directory = out / f"Policy{context.policy.policy_version}_{reference_date.replace('-', '')}"
    files = CohortReporter(context.policy).write(records, context.repository.list_candidates(), directory)
    typer.echo(f"wrote {files.eligibility_csv}, {files.cohort_csv}, {files.summary_md}")


@channels_app.command("activate")
def activate_channels(reference_date: ReferenceOption) -> None:
    """Makes the PASSED channels of this policy version and reference date the collected cohort (offline)."""
    context = Context()
    activator = CohortActivator(context.repository, context.collection, load_channel_attributes(context.settings.config_dir / "Channels.csv"))
    report = activator.activate(context.policy.policy_version, reference_date, datetime.now(UTC))
    typer.echo(f"active={report.activated} deactivated={report.deactivated}")


@app.command("status")
def show_status(profile: ProfileOption = None) -> None:
    """Prints quota per lane, videos per state, recent failures and the top unresolved title tokens."""
    context = Context(profile)
    now = datetime.now(UTC)
    usage = context.repository.load_usage(to_quota_day(now))
    for lane in Lane:
        typer.echo(f"{lane.value}: spent={usage.get(lane, 0)} remaining={context.budget.remaining(lane, now)}")
    typer.echo(f"active channels: {len(context.collection.list_channels())}")
    typer.echo(f"videos by state: {dict(sorted(context.collection.count_videos_by_state().items()))}")
    for failure in context.collection.list_recent_failures(5):
        typer.echo(f"  failed {failure['stage']} {failure['video_id']}: {str(failure['error'])[:120]}")
    for token, count in context.attribution.list_unresolved_tokens(5):
        typer.echo(f"  unresolved token: {token} ({count})")


if __name__ == "__main__":
    app()
