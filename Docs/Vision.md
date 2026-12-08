# Vision stages (frames and game classification)

Stages 6 and 7 of the pipeline (see `Docs/SystemDesign.md` sections 4 and 5.4). They find **which game is on screen and when**, for streams that have no chapters. Only stage 7 costs money.

## How it works

1. **Frames** (`collect frames`, no API key). Each video is split into 30-minute bins (`VISION_BIN_MS`); a final bin shorter than 5 minutes is merged into the previous one. Three frames per bin (`VISION_FRAMES_PER_BIN`) are taken at 1/6, 3/6 and 5/6 of the bin. A frame is a 2-second 480p clip fetched with `yt-dlp` (`download_ranges`) from which `ffmpeg` extracts one 768 px JPEG (about 10 seconds per frame). It is stored as `Data/Frames/{video_id}/{offset_s}.jpg`. A frame that fails (members-only, removed) is recorded and not retried. `ffmpeg` and `yt-dlp` must be installed and the machine must be able to reach YouTube.
2. **Classification** (`vision submit`, needs `OPENAI_API_KEY`). One request per frame to the Responses API with `OPENAI_VISION_MODEL` (default `gpt-5.4-mini`), reasoning off and image detail `low`. A strict JSON schema limits the answer to the candidate letters, `NON_GAME` or `OTHER_GAME`, plus a scene (`gameplay`, `menu_or_loading`, `talking_or_waiting`, `other`). The candidates (8 per video) are the game card, the games the title and chapters resolve to, the channel's usual games and common games. Judgments are cached per `(video, offset, model, prompt version)` and never sent twice.
3. **Attribution** (`attribute --all`). `BinAggregator` takes the majority of the frame answers of each bin (a tie or `OTHER_GAME` gives UNKNOWN) and merges consecutive bins with the same game into one segment. A game screen counts as the game even while the streamer talks; `NON_GAME` needs most frames of the bin to show no game. Priority: `MANUAL` > `CHAPTER` > `VISION` > `GAME_CARD` > `TITLE`. This step reads stored judgments only, so re-running it is free (resolver version 1.1.0).

`VISION_RUN_POLICY=no_chapters` limits stages 6 and 7 to videos whose description has no game chapters; `always` (default) processes every finished stream.

## Commands

| Command                                                | What it does                                                                                              |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------- |
| `uv run collector collect frames --max-videos N`       | Extracts the frames of up to N videos (shortest first).                                                   |
| `uv run collector vision submit --max-videos N`        | Submits the frames of up to N videos as Batch API jobs (50% price, results within 24 hours).              |
| `uv run collector vision submit --sync --max-videos N` | Calls the API frame by frame at the full price and stores the answers at once (for small runs and tests). |
| `uv run collector vision poll`                         | Imports the results of finished batches.                                                                  |
| `uv run collector attribute --all`                     | Rebuilds segments including the vision evidence.                                                          |

`collector daemon` runs `frames`, `vision submit` (batch) and `vision poll` each cycle, but only when `OPENAI_API_KEY` is set (`--frame-videos`, `--vision-videos`).

## Settings (`.env`, see `.env.example`)

| Variable                                  | Default        | Meaning                                                |
| ----------------------------------------- | -------------- | ------------------------------------------------------ |
| `OPENAI_API_KEY`                          | (none)         | Enables stage 7 and the daemon's vision stages.        |
| `OPENAI_VISION_MODEL`                     | `gpt-5.4-mini` | Model; it needs a price in `Config/VisionPrices.yaml`. |
| `VISION_BIN_MS` / `VISION_FRAMES_PER_BIN` | 1800000 / 3    | Bin length and frames per bin.                         |
| `VISION_RUN_POLICY`                       | `always`       | `always` or `no_chapters`.                             |
| `VISION_DAILY_BUDGET_USD`                 | 1.0            | Estimated spend allowed per UTC day.                   |
| `VISION_TOTAL_BUDGET_USD`                 | 9.0            | Lifetime cap (keep it below the limit set on the key). |

## Budgets and cost

- `CostTracker` estimates USD from the token usage the API returns and the prices in `Config/VisionPrices.yaml` (Batch API: 50%). Spend per day is stored in the catalog (`vision_spend`).
- **Before submitting**, the stage estimates the cost of the next video (about 800 input and 40 output tokens per frame) and stops when it would exceed either the daily or the lifetime cap. Batch jobs reserve their estimate at submission; `vision poll` replaces it with the real cost, and a failed batch releases it.
- Measured cost of `gpt-5.4-mini`: about USD 0.67 per 1,000 frames (USD 0.33 with the Batch API). Six frames per stream hour means about USD 4 (USD 2 batch) per 1,000 stream hours. The lifetime cap of USD 9 therefore covers roughly 4,500 stream hours as batches.
- The model comparison is in `ResearchNotes/20261207_Phase0Spike.md` (section 5).

## Small real test run

```
uv run collector collect frames --max-videos 3
uv run collector vision submit --sync --max-videos 3
uv run collector attribute --all
```

The synchronous run of 3 videos costs well under USD 0.10; the command prints the estimated spend and the remaining budget.
