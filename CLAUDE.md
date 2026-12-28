# CLAUDE.md v1.5.1

Check the newest version in [Gist](https://gist.github.com/konbraphat51/af909a374c59d306c2d2b3fd7788507e) every Monday (Last checked: 2026/12/29). If newer, replace `## User Requests` with the newest document and update the version number, and be careful not to erace `## Claude Notes`. Even if not newer, update the "Last checked" date in this line so that you don't have to make a duplicated fetch. If you noticed it is not updated since last Monday, update.

READ `CLAUDE.local.md` too if exists.

## User Requests

- To memorize repository-shared memory for every contributors, use the area of the bottom of this `CLAUDE.md` file
  - To memorize local-or-user-specific memory, write in `CLAUDE.local.md` file and gitignore it.
- Write SOLID, readable, and maintainable code
- Put system documents in `/Docs/`, research notes (if user ordered you to research) in `/ResearchNotes/`
- Write comments in English
  - Comments should be concise. Should be only single line per topic.
    - There is NO need to leave comments for each code update.
      - ex: "This code is left because of..."
      - ex: "This code is deleted because of..."
    - Be aware if the code readers would prefer to read your comments, or it is just noise for them.
  - Write comments for the responsibility of the file itself at the top
  - Write comments for each public class/method/variable
    - If Python, write in docstring format
    - If C#, write in XML format
    - If TypeScript, write in TSDoc format

```python:sample.py
def transcribe(
    self,
    all_pages: list[Image],
    blocker_result: BlockerResult,
) -> TranscriptionResult:
    """Transcribes every TEXT block of blocker_result, cropped from all_pages.

    Args:
        all_pages: Every page image, indexed by Block.page_number.
        blocker_result: The blocks detected by a Blocker, to be transcribed.
    """
    transcriptions: list[TranscriptionBlock] = []

    # for each block...
    for block in blocker_result.blocks:
        # ...OCR the block

        # if the block is not text...
        if block.block_type != BlockType.TEXT:
            # ...skip
            continue

        # image extraction
        block_image = self._extract_block_image(all_pages[block.page_number], block)

        # transcribe the block image
        text = self._ocr_block_image(block_image)
        transcriptions.append(TranscriptionBlock(block, text))

    return TranscriptionResult(transcriptions)
```

- Prepare English and Japanese versions for all documents for humans to read.

  - Make English version as the primary version, and Japanese version as the secondary version.
    - ex: `README.md` (English) and `README.ja.md` (Japanese)
  - Documents only for AI agents does not require Japanese version.

- For research notes (if ordered), only either language is allowed. Match with the language of the user prompt.
  - Files in `/ResearchNotes` created by Claude must start from `YYYYMMDD_` prefix.
- all in-UI text should be in English by default, but support Japanese localization.
- Everytime updated the code, check all documents and update them if necessary.
- Debug the frontend by yourself
- Make granular commits for each unit of implementation. One commit per small, self-contained unit. Do not bundle a whole subsystem into one commit. Commit each unit as soon as its checks pass.
  - Set Angular Conventional commit message prefixes.
    - For update in `/ResearchNotes/`, set prefix as `resn:`
  - You are allowed to run `git commit` without user's permission. But do not `git push` without user's permission.
    - But if you are in cloud environment (ex: Claude Code Cloud), you are always allowed to push. In this case, you must also create a PR in the GitHub repository.
- If you use Python
  - Use `uv` for package management
  - Enable strict typing
  - Add appropriate package for better code/quality
- If you use JavaScript/TypeScript
  - Use `pnpm` for package management
  - Add appropriate package for better code/quality
  - Use Vue for frontend
    - Granular components are preferred.
  - Write in Single File Component style, such as

```vue
<template>HTML</template>
<script>
export default {
  name:...
}
</script>
<style scoped></style>
```

- Write documents to understand the code architecture. Such as: class diagram, sequence diagram...
- In `/README.md`, write:

  - System Name as H1
  - Easy description of what system does
  - How to setup from `git clone`
  - How to run for second time and later
  - Important CLIs

- If API keys or other enviroment variables, read from `.env`

  - git ignore `.env`
  - create `.env.example`

- Regarding your response in chat session, be aware with the language the user used as prompt. If the user prompted you in Japanese, make your final chat response in Japanese. If English, English.

- Formatter:

  - Do not set line legth limit.
  - Use below:
    - Prettier for all available languages (Especially for JavaScript/TypeScript, HTML, JSON, YAML, MD)
      - indent: 2 spaces
    - Black for Python
    - Csharpier for C#

- If creating or replyinh GitHub issue through `gh` CLI, you must write `> This is written by [YOUR MODEL]` at the top of the message.

### Naming Conventions

#### For All Languages

- Directory Names: UpperCamelCase
- File Names: UpperCamelCase
- Class Names: Must be Noun. Must be postpositive (ex: `AppleGreen`, not `GreenApple`)
- Function Names: Must be verb. Start from verb (ex: `EatApple()`, not `AppleEater()`)
- Variable Names: Basically noun, but follow general conventions (ex: `is` for booleans). Make it postpositive when noun.

#### For Python

- Class Names: UpperCamelCase
- Function Names: snake*case. Privates starts from `*`
- Variable Names: snake*case. Privates starts from `*`

#### For C#

- Class Names: UpperCamelCase
- Function Names: UpperCamelCase
- Variable Names: lowerCamelCase
- Property Names: lowerCamelCase
- Enum Names: UpperCamelCase

#### For Rust

- File Name: snake_case

## Claude Notes

=Claude can freely edit below this line. Use this area to share project knowledge throught different chat sessions. Capture conventions, structure, commands, and gotchas so that agents joining later stay consistent with existing decisions.=

- Design source of truth: `Docs/SystemDesign.md` (ja: `Docs/SystemDesign.ja.md`). Status as of 2026-12-07: channel selection, quota lanes and the Phase 1 archive pipeline (discover → metadata → chat → normalize → attribute → export/query) are implemented; §17 maps modules and lists deviations. Vision (stages 6–7, `gpt-5.4-mini`) is implemented too; live capture and `ApiScheduler` are design only. Owner decisions of 2026-12-08 (issues #2–#8) are in Design §16.
- Pipeline layout: stages in `Stages/`, pure logic in `Attribution/` and `Text/`, SQL split by area into `CatalogRepository` (selection), `CollectionRepository` (channels/videos/runs) and `AttributionRepository` (games/segments), all on `Data/Catalog.sqlite`. New columns go in the repository's `MIGRATIONS`. CLI: selection commands in `Cli.py`, pipeline commands in `CollectionCli.py`, shared wiring in `CliContext.py`.
- Normalization needs `AUTHOR_HASH_SECRET` in `.env` (generated locally on 2026-12-07; never print or change it). Chat replay download time scales with message count (~70k messages ≈ 400 s).
- Core concept: game attribution is per **segment** (`video_id`, `start_ms`, `end_ms`), merged from pluggable `EvidenceExtractor`s by priority MANUAL > CHAPTER > VISION > GAME_CARD > TITLE. Segment boundaries (`source`) and game identity (`identity_source`) may come from different sources.
- VISION = cheap OpenAI vision model on sampled frames (3 per 30-minute bin, Batch API, candidate-constrained JSON output). Only `VisionClassificationStage` makes paid calls, so re-attribution is always free.
- Channel inclusion is decided only by the versioned criteria C1–C6 in `Config/ChannelPolicy.yaml`; exact spec in `Docs/ChannelPolicy.md` (keep it in sync with the YAML and bump `policy_version` on any change). Discovery source never decides inclusion. No manual inclusion; manual exclusion only with a logged reason. Each dataset version uses one fixed cohort.
- Every Data API call is charged to a lane by `QuotaBudget` before it is sent (`YouTubeApiClient`); `ApiScheduler` with persisted work items is not built yet. Lanes: lanes L1 Operational > L2 Backfill (time-sliced round-robin) > L3 Eligibility > L4 Discovery. The quota day is Pacific Time. Never prioritize by popularity (Design §4.3).
- Export is a star schema plus DuckDB views; `DatasetQuery` filters by game / comment / channel / time (Design §6.4).
- The Data API does not expose the game title; it comes from the watch-page game card (`ytInitialData`). As of 2026-12-07 it sits in `engagementPanels` → `videoAttributesSectionViewModel` (footer icon `GAMING_LOGO`), not in `richMetadataRenderer`; YouTube changes this layout, so re-check live pages before large runs.
- Gotcha: on Windows, `zoneinfo` needs the `tzdata` package (already a dependency).
- Package: `Src/GameChatCollector/` (UpperCamelCase dirs and files). Tests in `Tests/Test*.py` (pytest `python_files` is set for that). `uv run pytest`, `uv run mypy` (strict), `uv run ruff check Src Tests`, `uv run black Src Tests`, `pnpm dlx prettier@3.3.3 --write` for md/yaml.
- The API key is read from `YOUTUBE_API_KEY` or `YT_API` (cloud env sets `YT_API`). Never print it.
- Gotcha: YouTube watch pages (and anything on www.youtube.com except RSS) redirect cloud IPs to google.com/sorry. Do not try to bypass it; C5 (`check-chat`) must run on the user's network. The Data API works from the cloud.
- Gotcha: `search.list` results decay 20–60 days after publication, so the search frame only covers the last 28 days (`frame_days`).
- Cohort outputs are committed under `Cohorts/Policy<version>_<YYYYMMDD>/`; `Data/` (catalog, raw responses) is git-ignored and lost when the cloud container is reclaimed.
- C5 for the 2026-11-24 cohort was measured on 2026-12-07 from the user's Windows machine (1,809 pages, no bot check at ~1 req/s): the 1.0.0 cohort is 248 PASSED. Under policy 1.1.0 (2026-12-08) 11 of them fail C6, giving the cohort of 237 active channels (`Cohorts/Policy1.1.0_20261124/`).
- Policy 1.1.0 (accepted 2026-12-08): `review_all` makes every C1–C5 passer C6 PENDING until it has a row in `Config/ChannelTypeReviews.csv`; `no_game_card` flag and checklist Q0 (not video games). A new version with unchanged C1–C5 reuses measurements via `channels carry-over`. Candidates come only from the Data API search frame (owner decision, 2026-12-12): do not add other candidate sources to the cohort.
- C6 decisions are human by default (`Config/ChannelTypeReviews.csv`). Claude fills them in only when the user explicitly delegates them (done once on 2026-12-07); log `reviewer` as `Claude (delegated by user)` and cite the checklist question in `reason`.
- Title abbreviations (マイクラ, APEX, スト6, ...) never match game-card names: add them to `Config/GameAliases.csv` (game_id from the `games` table) and put agency names or generic words in `STOP_WORDS` (`Attribution/GameResolver.py`). `collector attribute` prints the top unresolved tokens to guide this.
- Data location (2026-12-09): `DATA_DIR=D:/YtLiveCommentsGameJp/Data` in `.env` (C: had 27 GB free; a year needs ~70 GB). D: is a USB HDD (Seagate Expansion): since 2026-12-12 the catalog lives on the C: SSD via `CATALOG_PATH=C:/YtLiveCommentsGameJp/Catalog.sqlite` (a full read of `videos` took 6 min on D:, 1 s on C:). The old D: copy is renamed `Catalog.sqlite.moved-to-C-20261212`; ad-hoc queries must open the C: path. `raw_artifacts.path` holds keys relative to `Raw/` (`RawStore.to_key`/`resolve`), so the folder can move. The repo's `Data/` is no longer used. `D:/YtLiveCommentsGameJp/Excluded/` (outside `Data/`, never read by the pipeline) holds chat data of channels removed from the cohort, each folder with a `Manifest.csv`.
- YouTube request budget (2026-12-09): all YouTube-facing work is charged to `Context.youtube_budget` (`Config/YouTubeBudget.yaml`, 1,500 units/h since 2026-12-09 06:00, owner-approved maximum; watch page 1, chat 4, frame clip 2). Since 2026-12-10 the daemon ran 3 parallel chat downloads (owner-approved), but repeated hourly blocks on 2026-12-11 led to 2 on 2026-12-12 (default of `DaemonCli`). The task is registered without extra arguments, so `DaemonCli` defaults apply (re-register after changing them only if the task carries arguments). New YouTube-facing code must spend from it. Raise the cap only in steps while no bot check appears.
- Crash safety: write data files through `Storage/AtomicFile.replace_on_success` and change a video's state only after its files are complete; `StartupCleaner` removes `*.partial.*` leftovers when the daemon starts.
- `collector daemon` is the continuous collector, limited to `Config/CollectionWindow.yaml` (owner: 2025-12-01..2026-12-01; since 2026-12-09 in a fixed random order, `order: RANDOM`, seed fixed per dataset version). It runs as Task Scheduler task `GameChatCollectorDaemon` (registered 2026-12-08, via `uvw`, with a tray icon). `Stop-ScheduledTask` leaves the Python processes running: stop with the tray menu or `Scripts/StopCollector.ps1`, and always stop it before `check-chat`. The catalog is opened via `Storage/CatalogConnection.open_catalog` (WAL, 30 s busy timeout) so CLI commands can run alongside it; new repositories must use it.
- Gotcha (2026-12-08): ffmpeg gets 403 on direct googlevideo URLs. Take frames from a short clip downloaded by yt-dlp (`download_ranges`); deno + `yt-dlp-ejs` (Python deps) solve the JS challenge without `--remote-components`.
- Human tasks are tracked as Japanese GitHub issues (posted and closed with `gh`, on the owner's account).
- Vision spending goes only through `CostTracker` (`VISION_DAILY_BUDGET_USD`, `VISION_TOTAL_BUDGET_USD`). The current OpenAI key is capped at USD 10 and expires about 2027-01-07 (about USD 0.27 used by 2026-12-08). Never call the real API from tests.
- Gotcha (2026-12-08): even the user's home network got `google.com/sorry` after ~150 yt-dlp clip downloads plus daemon watch-page reads in one morning. Never run frame sampling, `check-chat` and the daemon at the same time; when blocked, wait hours (the daemon backs off) and never try to bypass it.
- Scratch space (2026-12-11): chat downloads are staged in `Data/Scratch` (D:), not the system temp folder on C:. New code that writes big temporary files must use `Data/` too; `StartupCleaner` clears stale `chat_*` folders there.
- Post-stream comments (2026-12-29): `collect comments` / `normalize-comments` use the Data API only (lane L2, `video_comments` table, raw in `Raw/Comments/`, Parquet in `Normalized/Comments/`). Limits and the daemon switch (`is_enabled`, set by the owner) are in `Config/CommentCollection.yaml`. `Context().build_comment_collector()` is the wiring. Exported as `comments.parquet` / `video_comments.parquet` / view `v_comments` with stream-level `game_ids` (owner decision, 2026-12-29); `DatasetQuery` covers chat only.
