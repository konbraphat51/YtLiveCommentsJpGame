# Annotation Guide

Japanese version: [AnnotationGuide.ja.md](AnnotationGuide.ja.md)

This guide explains how to validate the game attribution (Docs/SystemDesign.md sections 5-6) by hand. A person watches a small random sample of segments and judges whether the predicted label is right. The result gives the accuracy of each attribution source with a confidence interval.

## Budget (5 person-hours)

Planning figure: 1.5 minutes per item.

| Part                                                     | Items | Time                  |
| -------------------------------------------------------- | ----: | --------------------- |
| Sample, annotator A (160 regular + 20 calibration items) |   180 | 4.5 h                 |
| Calibration, annotator B (the same 20 items)             |    20 | 0.5 h                 |
| Total                                                    |       | 5.0 h (4.5 h + 0.5 h) |

`--size 180` is the number of distinct segments and includes the calibration items. The 20 calibration items appear twice in the CSV, once for each annotator.

## Workflow

1. Create the sample (offline; it reads `Data/Catalog.sqlite`):

   ```
   uv run collector annotate sample --out Annotation/Round1.csv
   ```

   Options: `--size` (default 180), `--calibration` (default 20), `--seed` (default 0, same seed and catalog give the same sample), `--minimum-per-source` (default 20, so small sources such as TITLE or UNKNOWN are not drowned out), `--normalized-only` (only videos that have normalized chat).

   The sample is stratified by attribution source (CHAPTER, GAME_CARD, TITLE, MANUAL, VISION, UNKNOWN if present). Sizes are proportional to the number of segments per source, with the minimum above. Because small sources are over-represented, the overall accuracy printed by `evaluate` is the accuracy of the sample, not of the whole dataset; use the per-source accuracy and weight it by the source's share of segments if a dataset-level figure is needed.

2. Open the CSV in a spreadsheet (UTF-8). Annotator A fills in every row. Annotator B fills in only the rows with `is_calibration = y` (the second copy of each calibration item), without looking at A's answers. Fill `annotator` with a short name in every row you edit; calibration needs two different names.

3. Evaluate:

   ```
   uv run collector annotate evaluate Annotation/Round1.csv
   ```

   It prints the report and writes `Annotation/Round1.md` next to the CSV.

## Columns

Columns before `gold_label_type` are filled in by the tool; do not edit them.

| Column                                                                                  | Meaning                                                                      |
| --------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `segment_key`                                                                           | `video_id:start_ms`, the identity of the segment                             |
| `is_calibration`                                                                        | `y` if two people annotate the item                                          |
| `video_url`                                                                             | Opens the video at the segment start (`&t=` seconds)                         |
| `video_title`, `channel_title`                                                          | Context only                                                                 |
| `start`, `end`                                                                          | Segment range, h:mm:ss                                                       |
| `predicted_game_title`, `predicted_game_id`, `predicted_label_type`, `predicted_source` | The attribution to judge                                                     |
| `gold_label_type`                                                                       | Your answer: `GAME`, `NON_GAME` or `UNKNOWN`                                 |
| `gold_game_title`                                                                       | The game you saw (required if the prediction is wrong and the truth is GAME) |
| `is_correct`                                                                            | `y` if the prediction is right as a whole, otherwise `n`                     |
| `note`                                                                                  | Free text for doubtful cases                                                 |
| `annotator`                                                                             | Your short name                                                              |

## Decision rules

Judge what is on screen and being played during the segment, mainly in the first and the middle minutes of the range. Do not rely on the title or the chat.

- GAME: a video game is being played (or shown as the main content). `gold_game_title` is that game. Different editions or sequels are different games.
- Judge the prediction as a whole. `is_correct = y` needs the right label type and, for GAME, the right game. A GAME prediction with the wrong game is `n`.
- Multi-game segment: if the range contains more than one game, judge the game that occupies most of the time (look at the middle and the end too). If no game clearly dominates, set `gold_label_type = UNKNOWN`, put the games in `note`, and mark the prediction `n` (the segment boundary is wrong).
- NON_GAME: free talk, singing, drawing, watching videos, reaction, waiting screen, ending or opening screens, or anything that is not a game. A game running in the background only as a still wallpaper while the streamer talks counts as NON_GAME.
- Menus, lobbies, loading and character select of a game: count as that game (GAME). Long idle waiting rooms with no game content (a standby screen with BGM) are NON_GAME.
- Collaboration or viewer-participation streams: the game being played counts, even if others are streaming it too.
- UNKNOWN: you cannot tell (members only, deleted or private video, no video content). Predicted UNKNOWN with gold GAME or NON_GAME is `n`; predicted UNKNOWN with gold UNKNOWN is `y`. Do not guess: use `note`.
- If you cannot name the game, search the game's UI or ask the channel's community; if still unknown, set `UNKNOWN` and write what you saw in `note`.

## Calibration

The 20 calibration items are annotated by two people independently. `evaluate` reports Cohen's kappa on `gold_label_type`. Rough reading: below 0.6 means the rules above are understood differently; discuss the disagreeing items, refine the rules and re-annotate before trusting the accuracy figures. Disagreements on `gold_game_title` are listed by comparing the two rows manually.

## Reading the report

- Accuracy per source with the Wilson 95% interval (wide intervals mean few items).
- A label type confusion table (rows: predicted, columns: gold) to see whether errors are GAME/NON_GAME mix-ups or UNKNOWN misses.
- Items without `is_correct` are excluded from the accuracy and counted separately. When a segment was judged twice, the first judged row in file order is used for accuracy.
