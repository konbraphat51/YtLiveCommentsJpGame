# YouTube Data API Quota Extension Request (Draft)

A ready-to-submit draft for Google's "YouTube API Services - Audit and Quota Extension Form". Replace every `<PLACEHOLDER>` before submitting. Values marked **(assumption)** are not measured yet; verify them against `Data/Catalog.sqlite` (`quota_usage` and the video counts) and update them first.

## 1. Applicant

| Field                  | Value                                        |
| ---------------------- | -------------------------------------------- |
| Name                   | `<YOUR NAME>`                                |
| Organization / Lab     | `<ORGANIZATION OR "Independent researcher">` |
| Contact e-mail         | `<CONTACT EMAIL>`                            |
| Country                | `<COUNTRY>`                                  |
| Google Cloud project   | `<PROJECT ID / NUMBER>`                      |
| API client (key) owner | `<GOOGLE ACCOUNT>`                           |
| Website / repository   | `<URL, if public>`                           |

## 2. Purpose of the API client

The client is a non-commercial, academic research tool. It builds a dataset of **live-stream chat of Japanese game streamers**, in which every chat message is linked to the game being played at that moment, so that researchers can study how audiences talk about different games (language use, reactions, community dynamics).

- No end-user application, no advertising, no monetization, no redistribution of YouTube videos or thumbnails.
- The Data API is used only for public metadata: channel statistics, upload lists, video metadata (title, category, live-streaming details, duration) and for the public comments posted under collected streams. Chat messages are not available through the Data API and are read from the public chat replay of finished streams, at a low request rate.
- Output is an analysis dataset in which commenters are pseudonymized (below). Planned release: aggregated statistics and a pseudonymized dataset for research use only, subject to the terms of service and the applicable ethics review `<ETHICS REVIEW / IRB REFERENCE, if any>`.

## 3. Compliance

- **Pseudonymization**: author channel IDs are replaced by a keyed hash (HMAC with a secret that is never published). Display names and profile images are not stored in the dataset. Raw chat is kept only in a private archive.
- **Rate limiting**: every request goes through a rate limiter; chat replay download is limited to a few parallel connections. If the source blocks us (bot check) the stage stops and backs off, and we do not try to bypass it.
- **Quota discipline**: every Data API call is charged to a quota lane before it is sent, and the daily budget is never exceeded (Pacific-time quota day). Reads are batched (`videos.list` with 50 IDs per call).
- **No popularity ranking**: channels are included only by versioned, objective criteria (`Config/ChannelPolicy.yaml`); subscriber counts or view counts never decide inclusion or order of collection. Backfill is time-sliced round-robin so that small channels are not starved.
- **Public data only**: private, members-only and removed content is skipped. Deleted videos are not retained once detected `<state your deletion/refresh policy: e.g. re-check every 30 days>`.
- **Data retention and removal**: stored API data is refreshed at least every 30 days, and a takedown request from a channel owner removes their data from the dataset `<CONTACT FOR REMOVAL REQUESTS>`.

## 4. Current usage and estimate

Default daily quota: **10,000 units**. Measured on 2026-12-07/08 for the current cohort:

| Item                                     | Value                                          |
| ---------------------------------------- | ---------------------------------------------- |
| Cohort channels                          | 248                                            |
| Videos found per RSS cycle (15 per feed) | about 3,700 (RSS costs no quota)               |
| `videos.list`                            | 1 unit per call, up to 50 videos per call      |
| `playlistItems.list` (uploads backfill)  | 1 unit per call, up to 50 items per call       |
| `channels.list`                          | 1 unit per call, up to 50 channels per call    |
| `search.list` (candidate discovery)      | 100 units per call                             |
| Lane shares (default)                    | L1 30 %, L2 40 %, L3 20 %, L4 5 %, reserve 5 % |

Estimated need (measured on 2026-12-08 where stated; the rest are assumptions). Measured use on 2026-12-07 (PT), including a one-hour daemon run: L1 10, L2 297, L3 1,398 units.

| Work                                                                                                                                                   | Calculation      | Units               |
| ------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------- | ------------------- |
| One-off: register ~3,700 RSS videos (`videos.list`)                                                                                                    | 3,700 / 50       | about 74            |
| Ongoing: new uploads per day (measured 2026-12-08: about 300, of which about 135 are ended Gaming streams), 3 refetches each                           | 300 x 3 / 50     | about 18 per day    |
| One-off backfill, uploads playlists (assumption: 1,500 uploads per channel on average)                                                                 | 248 x 1,500 / 50 | about 7,440         |
| One-off backfill, metadata of the backfilled videos                                                                                                    | 248 x 1,500 / 50 | about 7,440         |
| One-off: comments under the collected streams (measured 2026-12-29: about 1.04 calls per stream)                                                       | 44,132 x 1.04    | about 46,000        |
| Candidate discovery for new cohorts: 100 `search.list` calls per day                                                                                   | 100 x 100        | 10,000 per day      |
| Eligibility measurement: `channels.list` + `playlistItems.list` + `videos.list` per candidate (assumption: 300 candidates per day, about 4 calls each) | 300 x 4          | about 1,200 per day |

The backfill of the current cohort (about 15,000 units) is not the constraint: at the default 40 % lane it finishes in about 4 days. **The constraint is candidate discovery**, because `search.list` costs 100 units and the default lane (500 units per day) allows only 5 calls per day, which is too slow to extend the cohort to cover Japanese game streamers beyond the first 248 channels and to repeat the search frame regularly.

**Requested daily quota: 50,000 units** (`<ADJUST AFTER VERIFYING THE ASSUMPTIONS>`), for the period `<START DATE>` to `<END DATE / ongoing for the duration of the project>`. Rough budget: L2 backfill 20,000 (the first weeks, then released), L3 eligibility 5,000, L4 discovery 15,000, L1 operations 5,000, reserve 5,000.

## 5. Quota allocation and controls

The client enforces the lanes locally (`QuotaBudget`): L1 operational (live and just-ended streams) > L2 backfill (time-sliced round-robin) > L3 eligibility > L4 discovery, unused shares form a shared pool only during the last 4 hours before the Pacific-time reset, and 5 % is a reserve that is never spent automatically. A lane that runs out is paused until the next quota day.

## 6. Supporting links

- Terms of Service acknowledgement: the client displays/uses data per the YouTube API Services Terms of Service and the Developer Policies `<CONFIRM>`.
- Design document: `Docs/SystemDesign.md` (quota lanes in section 4.3, privacy in section 12) `<LINK, if the repository is public>`.
