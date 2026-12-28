# Dataset Release

How a dataset version made by `collector export` is published. Decided by the project owner on 2026-12-08: no ethics review is required; publish from this GitHub repository; pseudonymize commenters and disclose broadcasting channels; data under CC BY-SA 4.0, source code under MIT.

- Japanese version: [DatasetRelease.ja.md](DatasetRelease.ja.md)

## What Is Published

| Item                                                  | Published | Notes                                                                                                                                                                                     |
| ----------------------------------------------------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Dataset/v<YYYYMMDD>/` (Parquet, DuckDB views)        | Yes       | Release asset, one archive per version                                                                                                                                                    |
| Post-stream comments (`comments.parquet`)             | Yes       | With text, pseudonymized like chat (owner decision, 2026-12-29). Read through the Data API: check the YouTube API Services terms on storing and redistributing API data before publishing |
| `MANIFEST.json`, `DATASHEET.md`, `LICENSE.md`         | Yes       | Inside the archive; also paste the datasheet in the release                                                                                                                               |
| Commenter channel IDs and display names               | No        | Only `author_key` (keyed HMAC)                                                                                                                                                            |
| `AUTHOR_HASH_SECRET`                                  | Never     | Publishing it would allow re-identification                                                                                                                                               |
| `Data/` (catalog, raw chat and comments, watch pages) | No        | Raw data stays local                                                                                                                                                                      |

## Steps

1. Export: `uv run collector export --version v<YYYYMMDD>`.
2. Check `DATASHEET.md` and `MANIFEST.json` (row counts, policy version, `license`).
3. Archive: `tar -czf v<YYYYMMDD>.tar.gz -C Dataset v<YYYYMMDD>`.
4. Publish: `gh release create dataset-v<YYYYMMDD> v<YYYYMMDD>.tar.gz --title "Dataset v<YYYYMMDD>" --notes-file Dataset/v<YYYYMMDD>/DATASHEET.md`.

GitHub release assets must each be under 2 GiB; split the archive by month partitions (`Messages/year_month=...`) if it is larger.

## Takedown

When a commenter or channel asks for removal, delete their rows (by `author_key` or `channel_id`), export a new version, and mark the old release as superseded.
