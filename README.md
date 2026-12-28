# GameChatCollector

A data-collection pipeline that builds a dataset of YouTube Live chat from Japanese game streamers. Each chat message is linked to the game title being played at that moment.

- Japanese: [README.ja.md](README.ja.md)
- Design: [Docs/SystemDesign.md](Docs/SystemDesign.md)
- Channel inclusion criteria and API priority rules: [Docs/ChannelPolicy.md](Docs/ChannelPolicy.md)
- Stream selection written for a paper's methods section: [Docs/SelectionPolicyForPaper.md](Docs/SelectionPolicyForPaper.md)

## Status

Channel selection and the archive pipeline (Phase 1 MVP) are implemented: stream discovery (RSS and backfill), metadata and game cards, chat replay download, normalization, game attribution from chapters, game cards and titles, the versioned dataset export, the query layer, a continuous collector daemon and attribution-validation tooling. The current channel policy is 1.1.0; its 2026-11-24 cohort of 237 channels, all found by the Data API search frame, is in [Cohorts/Policy1.1.0_20261124/](Cohorts/Policy1.1.0_20261124/) (the 1.0.0 cohort of 248 channels stays in [Cohorts/Policy1.0.0_20261124/](Cohorts/Policy1.0.0_20261124/)). Vision-based segmentation (frames classified by `gpt-5.4-mini`, see [Docs/Vision.md](Docs/Vision.md)) is implemented; live capture (Phase 3) and the persistent API work queue (`ApiScheduler`) are not built yet.

## Setup (first time)

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), a YouTube Data API v3 key, and a network where YouTube watch pages load (not a cloud IP address).

```bash
git clone https://github.com/konbraphat51/YtLiveCommentsJpGame.git
```

```bash
cd YtLiveCommentsJpGame
```

```bash
uv sync
```

Copy `.env.example` to `.env`. Set `YOUTUBE_API_KEY` (`YT_API` is also accepted) and `AUTHOR_HASH_SECRET` (a long random string that pseudonymizes commenters; never change it within a dataset). A year of collection needs about 70 GB; put the data folder on a large drive with `DATA_DIR` (for example `DATA_DIR=D:/YtLiveCommentsGameJp/Data`). The whole folder can be moved later, because the catalog stores raw-file keys relative to it. If that drive is an HDD, keep the catalog (`Catalog.sqlite`, under 1 GB) on an SSD with `CATALOG_PATH` (for example `CATALOG_PATH=C:/YtLiveCommentsGameJp/Catalog.sqlite`): it does many small random reads, and on a USB HDD a cycle of the daemon became several times slower.

## Running (second time and later)

Build or extend a cohort for a reference date. Each command stops cleanly when its quota lane is used up, so it can simply be run again on the next quota day (the day resets at midnight Pacific Time).

```bash
uv run collector channels discover --reference-date 2026-11-24 --max-calls 30 --profile bootstrap
```

```bash
uv run collector channels evaluate --reference-date 2026-11-24 --profile bootstrap
```

```bash
uv run collector channels check-chat --reference-date 2026-11-24
```

```bash
uv run collector channels report --reference-date 2026-11-24
```

To move a cohort to a new policy version whose C1–C5 rules are unchanged, carry the measurements over instead of measuring again (`channels carry-over --reference-date 2026-11-24 --from-version 1.0.0`).

`check-chat` reads watch pages and needs a network where YouTube serves them (cloud IP addresses get a bot check). To continue the 2026-11-24 cohort on another machine without spending quota again, copy `Cohorts/Policy1.0.0_20261124/Catalog.sqlite` (a snapshot of the catalog) to `Data/Catalog.sqlite` first. After logging C6 decisions in `Config/ChannelTypeReviews.csv`, run `apply-reviews` and then `report` again.

### Collecting chat

Make the PASSED channels of a cohort the collected channels, then run the pipeline. `collector run` does one tick of discovery, metadata, chat, normalization and attribution, so it can be scheduled (for example, every 30 minutes in Windows Task Scheduler).

```bash
uv run collector channels activate --reference-date 2026-11-24
```

```bash
uv run collector run
```

To collect continuously (forward plus unbounded backfill, each stage pausing when its quota lane is used up), run the daemon. It logs one line per stage per cycle to `<DATA_DIR>/Logs/Daemon.log`; stop it with Ctrl+C. `Scripts/RegisterCollectorTask.ps1` registers it to start at Windows logon without a console window (`Scripts/UnregisterCollectorTask.ps1` removes it). While it runs, a tray icon shows its state: green = collecting, blue = waiting for the next cycle, orange = a stage is backing off (for example after a YouTube bot check), grey = stopped. Its menu opens the log, restarts the daemon (useful when it hangs after a network change such as a VPN connection; same as `Scripts/RestartCollector.ps1`: it waits up to 2 minutes for a graceful exit, force-stops the rest and starts the task again) or stops it after the current stage; `Scripts/StopCollector.ps1` stops it from a shell. If the icon is hidden, drag it from the overflow area (^) onto the taskbar. Set `UI_LANGUAGE=ja` in `.env` for Japanese tray text.

Requests to YouTube itself are capped per hour by `Config/YouTubeBudget.yaml` (raise `hourly_units` in small steps only while no bot check appears).

Only broadcasts inside `Config/CollectionWindow.yaml` (currently 2025-12-01 to 2026-12-01, Japan dates) are collected, in a fixed random order (`order: RANDOM`), so whatever has been collected so far is a uniform sample of the period. A draft quota-extension request is in [Docs/QuotaIncreaseRequest.md](Docs/QuotaIncreaseRequest.md).

```bash
uv run collector daemon --chat-workers 3
```

To add past streams (lane L2), run `collect backfill` and then `collect metadata`. To build and query a dataset:

```bash
uv run collector export
```

```bash
uv run collector query --dataset Dataset/v20261207 --game マイクラ --keyword 草 --out Out/kusa.parquet
```

The same filters are available in Python through `GameChatCollector.Query.DatasetQuery`.

### Collecting post-stream comments

Comments posted under the archives are read through the Data API (about 1 unit per stream), once per stream and at least 14 days after it ended. Run the two commands below, or set `is_enabled: true` in `Config/CommentCollection.yaml` and restart the daemon to collect them continuously. The files are written to `<DATA_DIR>/Normalized/Comments/`; `collector export` publishes them as `comments.parquet` and the view `v_comments`, linked to the stream and all its games.

```bash
uv run collector collect comments --max-videos 1000
```

```bash
uv run collector collect normalize-comments
```

### Vision (frames and game classification)

Streams get their game and play time from sampled frames (3 per 30-minute bin): `collect frames` (yt-dlp and ffmpeg, no key), then `vision submit` (Batch API; `--sync` for small runs) and `vision poll`, then `attribute --all`. This needs `OPENAI_API_KEY` in `.env`; spending is capped by `VISION_DAILY_BUDGET_USD` and `VISION_TOTAL_BUDGET_USD`. `collector daemon` runs these stages only when the key is set. Details: [Docs/Vision.md](Docs/Vision.md).

```bash
uv run collector collect frames --max-videos 20
```

```bash
uv run collector vision submit --max-videos 20
```

```bash
uv run collector vision poll
```

### Validating attribution

Draw a stratified sample of segments for annotators ([Docs/AnnotationGuide.md](Docs/AnnotationGuide.md)), then score the filled-in CSV:

```bash
uv run collector annotate sample --out Annotation/Round1.csv
```

```bash
uv run collector annotate evaluate Annotation/Round1.csv
```

## Important CLIs

| Command                                | Purpose                                                                                               |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `collector channels discover`          | Adds candidates from `Config/ChannelCandidates.csv` and from the `search.list` frame (lane L4)        |
| `collector channels evaluate`          | Measures candidates for C1–C4 and C6 (lane L3)                                                        |
| `collector channels check-chat`        | Measures C5 (chat replay) from watch pages                                                            |
| `collector channels carry-over`        | Copies an earlier policy version's measurements into the current version and re-judges them (offline) |
| `collector channels apply-reviews`     | Re-judges stored evaluations after C6 review decisions (offline)                                      |
| `collector channels report`            | Writes `ChannelEligibility.csv`, `Cohort.csv` and `Summary.md` under `Cohorts/`                       |
| `collector channels activate`          | Makes the PASSED channels of a cohort the collected channels (offline)                                |
| `collector collect discover`           | Registers new uploads of cohort channels from RSS (no quota)                                          |
| `collector collect backfill`           | Registers past uploads slice by slice, round-robin over channels (lane L2)                            |
| `collector collect metadata`           | Refreshes video metadata (lanes L1/L2) and reads game cards after streams end                         |
| `collector collect chat`               | Downloads chat replays of finished game streams with yt-dlp                                           |
| `collector collect normalize`          | Writes normalized, pseudonymized message Parquet files                                                |
| `collector collect comments`           | Downloads the comments posted under collected streams through the Data API (lane L2)                  |
| `collector collect normalize-comments` | Writes normalized, pseudonymized comment Parquet files (offline)                                      |
| `collector attribute`                  | Labels videos with game segments (offline; `--all` re-attributes everything)                          |
| `collector run`                        | Runs discover, metadata, chat, normalize and attribute once                                           |
| `collector daemon`                     | Collects continuously: discover, backfill, metadata, chat, normalize, attribute in a loop             |
| `collector annotate sample`            | Writes a seeded, stratified sample of segments as an annotation CSV                                   |
| `collector annotate evaluate`          | Scores an annotated CSV: accuracy per source (Wilson 95%), confusion table, Cohen's kappa             |
| `collector export`                     | Writes a versioned dataset under `Dataset/` (Parquet, DuckDB views, manifest, datasheet)              |
| `collector query`                      | Filters a dataset by game, comment, channel and time and writes the result                            |
| `collector status`                     | Shows quota per lane, videos per state, recent failures and unresolved title tokens                   |

## Development

```bash
uv run pytest
```

```bash
uv run mypy
```

```bash
uv run ruff check Src Tests
```

```bash
uv run black Src Tests
```

## License and Publication

- Source code: MIT ([LICENSE](LICENSE)).
- Datasets made by `collector export`: CC BY-SA 4.0 (the license of Wikipedia text). Each export writes `LICENSE.md` and records `license` in `MANIFEST.json`.
- Commenters are pseudonymized (`author_key`); broadcasting channels are disclosed by ID and title. Authors of chat messages keep their rights in them, and use must follow the YouTube Terms of Service.
- Datasets are published from this GitHub repository as release assets (they are too large for git); see [Docs/DatasetRelease.md](Docs/DatasetRelease.md).
