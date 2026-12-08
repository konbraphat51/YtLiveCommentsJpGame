"""CLI commands of attribution validation: annotate sample and annotate evaluate (Docs/AnnotationGuide.md)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Annotated

import typer

from GameChatCollector.Annotation.AnnotationEvaluator import AnnotationEvaluator
from GameChatCollector.Annotation.AnnotationRecords import COLUMNS
from GameChatCollector.Annotation.SegmentSampler import SegmentSampler
from GameChatCollector.CliContext import Context

annotate_app = typer.Typer(help="Human validation of game attribution (Docs/AnnotationGuide.md).", no_args_is_help=True)


@annotate_app.command("sample")
def sample_segments(
    out: Annotated[Path, typer.Option(help="CSV to write, e.g. Annotation/Round1.csv.")],
    size: Annotated[int, typer.Option(help="Distinct segments to sample, calibration included (180 = 5 person-hours at 1.5 min/item).")] = 180,
    calibration: Annotated[int, typer.Option(help="Segments annotated by two people (listed twice in the CSV).")] = 20,
    seed: Annotated[int, typer.Option(help="Random seed; the same seed and catalog give the same sample.")] = 0,
    minimum_per_source: Annotated[int, typer.Option(help="Minimum items per attribution source (fewer if the source is smaller).")] = 20,
    normalized_only: Annotated[bool, typer.Option(help="Only segments of videos that have normalized chat.")] = False,
) -> None:
    """Writes a stratified random sample of segments as a CSV for human annotation."""
    records = Context().attribution.list_segment_records(normalized_only)
    sampler = SegmentSampler(seed, minimum_per_source)
    sampled = sampler.sample(records, size)
    rows = sampler.build_rows(sampled, min(calibration, len(sampled)))
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    typer.echo(f"segments={len(records)} sampled={len(sampled)} rows={len(rows)} out={out}")


@annotate_app.command("evaluate")
def evaluate_annotations(path: Annotated[Path, typer.Argument(help="The filled annotation CSV.")]) -> None:
    """Prints and writes (next to the CSV, .md) accuracy per source, label confusion and Cohen's kappa."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    evaluator = AnnotationEvaluator()
    report = evaluator.render_markdown(evaluator.evaluate(rows), path.name)
    report_path = path.with_suffix(".md")
    report_path.write_text(report, encoding="utf-8")
    typer.echo(report)
    typer.echo(f"report={report_path}")


def register_annotation_commands(app: typer.Typer) -> None:
    """Adds the annotate sub-app to the root CLI."""
    app.add_typer(annotate_app, name="annotate")
