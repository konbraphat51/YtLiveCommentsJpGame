# Selection of Target Game Streams (Text for a Paper)

This document describes, in a form that can be reused in the methods section of a paper, how the game live streams in the dataset were selected. It covers the channel cohort of policy version 1.1.0 (reference date 2026-11-24) and the stream collection window of 2025-12-01 to 2026-12-01.

- Japanese version: [SelectionPolicyForPaper.ja.md](SelectionPolicyForPaper.ja.md)
- Exact specification: [ChannelPolicy.md](ChannelPolicy.md), [ChannelTypeChecklist.md](ChannelTypeChecklist.md), `Config/ChannelPolicy.yaml`, `Config/CollectionWindow.yaml`
- Measured numbers: [Cohorts/Policy1.1.0_20261124/Summary.md](../Cohorts/Policy1.1.0_20261124/Summary.md), [Coverage.md](../Cohorts/Policy1.1.0_20261124/Coverage.md)

Sections 1–7 are the paper text. Section 8 lists points the authors should check before submission and is not part of the paper text.

---

## 1. Overview

Streams were selected in two steps. First, we defined a cohort of channels with a uniform set of six quantitative and qualitative inclusion criteria (C1–C6), applied identically to every candidate channel regardless of how it was found (Section 3). Second, we collected every public, completed live stream of the cohort channels in the Gaming category that was broadcast within a one-year collection window and had a chat replay (Section 5). The criteria, thresholds and parameters are fixed in a versioned configuration file (policy version 1.1.0); any change to them defines a new policy version, and each dataset version uses exactly one cohort.

Two principles guided the design. First, the way a candidate was discovered never decides whether it is included: candidates from keyword search and from agency rosters are measured by the same procedure and judged by the same thresholds. Second, popularity is used only as an inclusion threshold (C4) and never to prioritize data collection, so that a collection that stops early is not biased toward large channels.

## 2. Population Definition

We define the target population, "Japanese game streamers on YouTube", operationally as YouTube channels that (i) stream mainly in Japanese, (ii) regularly live-stream video games, (iii) have an established audience, (iv) leave chat replays available, and (v) are run by an individual streamer or VTuber rather than by a company or as a clip channel. Nationality and place of residence cannot be observed and are not used. The self-declared `country` field of a channel is often empty and is recorded but not used.

All channel-level measures are taken over an observation window W of 180 days that ends at the reference date R (00:00 UTC): W = [R − 180 days, R). For the cohort used here, R = 2026-11-24 and W = [2026-05-28, 2026-11-24).

A **live stream** is a public upload whose `liveStreamingDetails` contain both an actual start and an actual end time, whose actual start lies in W, and whose actual duration is at least 15 minutes; the duration rule removes test streams and most premieres. A **game stream** is a live stream in YouTube video category 20 (Gaming). We use the category rather than YouTube's game card because the Data API does not expose the game title, and the game card is offered only in the Gaming category.

## 3. Candidate Discovery

Candidates came from two independent sources.

**Search frame.** We queried the YouTube Data API `search.list` for completed live videos in the Gaming category (`type=video`, `eventType=completed`, `videoCategoryId=20`, `regionCode=JP`, `relevanceLanguage=ja`, `order=date`, 50 results per call). Because videos disappear from search results 20–60 days after publication (Rieder, Padilla & Coromina 2025), search points were restricted to the 28 days before R. Each search point i covers the 6 hours before a time T_i, where the day offset of T_i follows the base-2 van der Corput sequence over the 28 days and its hour of day advances by 7 hours per point (7 is coprime with 24, so all hours are visited). The query term rotates over four values (none, 配信 "stream", 実況 "playthrough", ゲーム "game"), because time slicing alone does not stabilize search results (Efstratiou 2025). Any prefix of this sequence covers days, hours and terms evenly. Thirty search points returned 1,426 videos from 1,274 unique channels.

**Agency rosters.** To estimate the coverage of the search frame, we added the public talent rosters of two major VTuber agencies, hololive (43 channels) and NIJISANJI (172 channels), as a second source. Roster channels were measured and judged exactly like search candidates; a roster never decides inclusion.

In total, 1,467 unique candidate channels were evaluated. The discovery source of every candidate is recorded, so that the composition of the cohort by source can be reported.

## 4. Inclusion Criteria

A channel enters the cohort only if it passes all six criteria in Table 1. Undefined values fail (for example, C1 and C3 fail for a channel without live streams in W).

**Table 1. Channel inclusion criteria (policy 1.1.0).**

| ID  | Criterion               | Measure                                                                                                                                                           | Threshold                |
| --- | ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| C1  | Japanese language       | Share of live-stream titles in W that contain at least one hiragana (U+3041–U+3096) or katakana (U+30A1–U+30FA) character, excluding `・` and `ー`                | ≥ 0.80                   |
| C2  | Game-streaming activity | Number of game streams in W                                                                                                                                       | ≥ 8                      |
| C3  | Game-streaming share    | Game streams ÷ live streams in W                                                                                                                                  | ≥ 0.30                   |
| C4  | Audience size           | Subscriber count reported by `channels.list` on the evaluation day; a hidden count fails                                                                          | ≥ 10,000                 |
| C5  | Chat availability       | Share of a reproducible sample of up to five game streams whose archive offers a chat replay                                                                      | ≥ 0.50                   |
| C6  | Channel type            | Most Gaming-category streams are of video games; not a clip, re-upload or compilation channel; not a company, publisher, media or team channel; not made for kids | Must hold (manual check) |

**C1 (language).** Kana are specific to Japanese, whereas kanji are shared with Chinese, and a single stream title is too short for reliable statistical language identification (Jauhiainen et al. 2019). Aggregating over all titles in W, as YouNiverse does at the channel level (Ribeiro & West 2021), tolerates occasional titles without kana such as `【APEX】rank`. The middle dot and the prolonged sound mark are excluded because they also appear in non-Japanese text.

**C2 and C3 (activity and topical share).** C2 requires on average one game stream every 22.5 days, the smallest regular-activity requirement that still yields enough streams per channel for per-channel analysis. We found no precedent for this value and treat it as a researcher-defined threshold supported by the sensitivity analysis in Section 6. C3 and C4 follow the closest precedent on YouTube, Ledwich & Zaitsev (2019), who selected channels with more than 10,000 subscribers and more than 30% of content on the topic.

**C4 (size).** The threshold of 10,000 subscribers is also used by YouNiverse (Ribeiro & West 2021) and is 10–20 times YouTube's monetization entry levels (500 or 1,000 subscribers); it therefore marks an established community rather than a monetization rule. Because audience size changes the nature of chat (Nakandala et al. 2017), C4 is the threshold that affects the cohort most, and we report its sensitivity.

**C5 (chat).** The dataset requires chat replays, and a channel that disables them on most streams adds collection cost without data. The sample consists of the k = min(5, number of game streams) game streams with the smallest SHA-256 hash of the video ID and a fixed salt, which gives a reproducible pseudo-random sample instead of the most recent streams. Availability is read from the public watch page.

**C6 (channel type).** Channel type cannot be judged reliably by a machine. Channels marked as made for kids (chat is disabled) fail automatically. Every other channel that passes C1–C5 is judged with a written checklist whose questions are answered in order, and the first applicable answer decides: (Q0) Are most of the channel's Gaming-category streams not of video games (for example stock trading, sports talk, real-world prize crane games, pachinko or pachislot)? → fail. (Q1) Are most uploads edited excerpts of another person's streams, re-uploads or compilations? → fail. (Q2) Is the channel run by a game publisher, platform, media company or esports team, rather than by an individual streamer or VTuber talent? → fail; the channels of individual talents of a VTuber agency are not company channels, whereas the agency's own group channel is. (Q3) Otherwise → pass. Only public information (channel page, description and recent uploads) is used, never subscriber counts or popularity. Keyword flags (for example 切り抜き "clip" or 公式 "official" in the channel title) and a flag for channels with no game card on any of at least three sampled streams are shown to the reviewer as hints, but do not decide. Each decision is logged with the question number and a short reason.

**Evaluation procedure.** Evaluation is staged so that expensive measurement is spent only where a pass is possible. (1) A batched `channels.list` call screens out candidates that are made for kids, have no kana in the channel title, channel description or any discovered video title, or have fewer than 5,000 subscribers or a hidden count. The screening floor of 5,000 is half the C4 threshold, so that the sensitivity analysis can go down to 5,000. (2) The remaining candidates are measured by reading the uploads playlist (newest first, back to 14 days before the start of W, at most 1,000 items) and `videos.list`, which gives C1–C4. (3) C5 is measured from watch pages at most one request per second. (4) C6 is decided by the checklist. Measured values and outcomes are stored for every candidate, including excluded ones.

## 5. Stream Selection Within the Cohort

For each cohort channel, we enumerated uploads through the channel's uploads playlist and RSS feed, and retained a video for chat collection only if all of the following held:

1. its broadcast time (actual start time, or the publication time if absent) falls within the collection window of 2025-12-01 to 2026-12-01 (Japan Standard Time, both dates inclusive);
2. it is still public and is returned by `videos.list`;
3. it is a completed live stream (it has an actual end time);
4. its video category is Gaming (category 20);
5. its watch page, read at least two hours after the stream ended, shows a chat replay, and the replay could be downloaded (a video is given up after three failed attempts).

Members-only, private and deleted streams are never collected. Metadata are re-fetched two hours after the end of each stream, when the archive is final and streamers have usually added chapters. Streams were processed in a fixed pseudo-random order (a permutation by the SHA-256 hash of the video ID and a fixed seed), so that any prefix of the collection is a uniform random sample of the streams in the window.

Within each selected stream, the game being played is attributed per time segment rather than per video: segment boundaries and game identities are taken, in order of priority, from manual annotation, description chapters, a vision model applied to sampled frames, YouTube's game card and the title. Segments in which no game can be determined are labeled unknown and excluded from the default export.

## 6. Resulting Cohort

Of 1,467 candidates, 904 were stopped at screening (832 for C4, 93 for C1, 1 for C6) and 563 were fully measured. Among measured candidates, 26 failed C1, 47 failed C2, 48 failed C3, 90 failed C4, 25 failed C5 and 12 failed C6 (a candidate can fail several). Of the 394 candidates reviewed for C6, 12 failed: 8 because their streams were not of video games (Q0) and 4 as company or publisher channels (Q2). The final cohort contains **382 channels**: 237 found by the search frame and 167 found by a roster, with 22 found by both.

Within W, the cohort channels have a median of 161,000 subscribers (range 10,000–4,450,000), 88 game streams (range 9–384) and 318 hours of game streams per channel.

**Coverage.** Treating the search frame and the rosters as two captures, Chapman's bias-corrected Lincoln–Petersen estimator (Chapman 1951), N̂ = (n₁+1)(n₂+1)/(m+1) − 1 with n₁ = 237, n₂ = 167 and m = 22, gives an eligible population of about 1,737 channels (95% CI 1,123–2,352), so the search frame alone covers about 14% of eligible channels. Because both sources favor active, well-known channels, they are positively dependent, and the true population is probably larger. The search frame alone is therefore not representative, and both sources are part of the cohort.

**Sensitivity.** Table 2 varies one threshold at a time among the candidates that pass the other criteria (C5 not applied, so the policy row is 386 rather than 382). The kana share is bimodal, so C1 is insensitive between 0.5 and 0.9; C2 and C3 change the cohort by a few percent over wide ranges; C4 is the binding criterion, and the cohort is roughly log-uniform in size. Analyses that depend on audience size should therefore stratify by subscriber band.

**Table 2. Channels passing when one threshold is varied.**

| Criterion | Values → channels passing (policy value in bold)                         |
| --------- | ------------------------------------------------------------------------ |
| C1        | 0.50 → 390, 0.70 → 387, **0.80 → 386**, 0.90 → 383, 1.00 → 335           |
| C2        | 4 → 393, 6 → 388, **8 → 386**, 12 → 383, 16 → 377, 24 → 364              |
| C3        | 0.10 → 400, 0.20 → 396, **0.30 → 386**, 0.50 → 367, 0.70 → 307           |
| C4        | 5,000 → 472, **10,000 → 386**, 20,000 → 325, 50,000 → 270, 100,000 → 230 |

## 7. Limitations

- **Coverage of the frame.** Search results are not a random sample of YouTube (McGrady et al. 2023; Rieder, Matamoros-Fernández & Coromina 2018), and a channel's chance of being found by the search frame grows with how often it streams in the Gaming category. The rosters cover only two agencies. The cohort is therefore a well-defined but non-random subset of the eligible population.
- **Category as the game signal.** Game streams labeled with another category are missed, and non-game streams labeled Gaming are counted; C6 (Q0) removes channels where the latter dominate.
- **Timing of the cohort.** Eligibility is measured over the 180 days before 2026-11-24, while streams are collected from 2025-12-01. Channels that were active only early in the collection window, or that stopped streaming, are not in the cohort, and channels that started streaming during the window contribute streams only from their start.
- **Stream-level rules.** The 15-minute minimum applies to the channel measures, not to collected streams, and premieres in the Gaming category cannot be distinguished from live streams through the API; short streams can be filtered at analysis time.
- **Subscriber counts** are rounded by the API to three significant figures, and roster channels were measured on a later evaluation day than search candidates.
- **Chat.** Messages removed by moderators are absent from chat replays.

## References

- Chapman, D. G. (1951). Some properties of the hypergeometric distribution with applications to zoological sample censuses. _University of California Publications in Statistics_, 1, 131–160.
- Efstratiou, A. (2025). On YouTube Search API use in research. _Proceedings of the ACM Internet Measurement Conference (IMC 2025)_.
- Jauhiainen, T., Lui, M., Zampieri, M., Baldwin, T., & Lindén, K. (2019). Automatic language identification in texts: A survey. _Journal of Artificial Intelligence Research_, 65, 675–782.
- Ledwich, M., & Zaitsev, A. (2019). Algorithmic extremism: Examining YouTube's rabbit hole of radicalization. arXiv:1912.11211.
- McGrady, R., et al. (2023). Dialing for videos: A random sample of YouTube. _Journal of Quantitative Description: Digital Media_, 3.
- Nakandala, S., Ciampaglia, G. L., Su, N. M., & Ahn, Y.-Y. (2017). Gendered conversation in a social game-streaming platform. _Proceedings of ICWSM 2017_.
- Ribeiro, M. H., & West, R. (2021). YouNiverse: Large-scale channel and video metadata from English-speaking YouTube. _Proceedings of ICWSM 2021_.
- Rieder, B., Matamoros-Fernández, A., & Coromina, Ò. (2018). From ranking algorithms to 'ranking cultures'. _Convergence_, 24(1).
- Rieder, B., Padilla, & Coromina, Ò. (2025). Forgetful by design? _Information, Communication & Society_.

---

## 8. Notes for the Authors (Not Part of the Paper Text)

- **C6 reviewer.** All 394 C6 decisions in `Config/ChannelTypeReviews.csv` were made by Claude (an AI assistant) on the project owner's delegation, following the checklist. The paper text above does not name the reviewer. Disclose this, for example: "C6 was judged by an LLM-based assistant following the checklist, and the decisions with their reasons are published with the dataset". Consider having a human audit a random sample and report the agreement.
- **Roster contents and date.** The rosters were compiled on 2026-12-08 from the agencies' public talent lists. The NIJISANJI list also contains NIJISANJI EN talents. They were judged by C1 like any other candidate: 14 roster channels failed C1, and no NIJISANJI EN channel is in the cohort. Of the 215 roster channels, 167 passed and 48 failed (C3 37, C2 33, C5 20, C1 14; a channel can fail several). State the compilation date and, if needed, the list URLs.
- **Bibliographic details.** These references come from [ResearchNotes/20261124_ChannelSelectionCriteria.md](../ResearchNotes/20261124_ChannelSelectionCriteria.md). Complete and verify them before submission (author names for Rieder, Padilla & Coromina 2025 and McGrady et al. 2023, full subtitles, pages and DOIs).
- **Numbers to update.** The stream counts per state and the collection progress change while the daemon runs. Take the final figures from the exported dataset's `MANIFEST.json` and the catalog, not from this document.
- **Design vs. implementation.** The system design lists premieres as out of scope, but the implementation does not filter them at the stream level (Section 7). If this matters for the analysis, apply a duration filter at export or analysis time and state it.
