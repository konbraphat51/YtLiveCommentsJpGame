# Selection of Target Game Streams (Text for a Paper)

A short subsection on stream selection for the methods section of a paper that uses this dataset. The full specification is in [ChannelPolicy.md](ChannelPolicy.md), and the measured numbers are in [Cohorts/Policy1.1.0_20261124/Summary.md](../Cohorts/Policy1.1.0_20261124/Summary.md).

- Japanese version: [SelectionPolicyForPaper.ja.md](SelectionPolicyForPaper.ja.md)

---

### Stream Selection

We selected streams in two steps: first a cohort of channels, then the streams of those channels.

**Channels.** We collected candidate channels from two sources. The first was YouTube Data API searches for completed live streams in the Gaming category in the Japan region, spread evenly over days, hours and query terms within the 28 days before the reference date of 2026-11-24 (Rieder et al. 2025; Efstratiou 2025). The second was the public talent rosters of two VTuber agencies, hololive and NIJISANJI. Every candidate was judged by the same six criteria over the 180 days before the reference date, whatever its source:

- (C1) at least 80% of its live-stream titles contain kana;
- (C2) at least 8 game streams, that is, live streams of 15 minutes or more in the Gaming category;
- (C3) game streams make up at least 30% of its live streams;
- (C4) at least 10,000 subscribers;
- (C5) a chat replay on at least half of a reproducible random sample of up to five game streams;
- (C6) it is an individual streamer's or VTuber's channel whose streams are mostly video games, not a clip, company or made-for-kids channel.

C3 and C4 follow Ledwich and Zaitsev (2019). An LLM-based assistant judged C6 with a written checklist, and the decisions and their reasons are released with the dataset. Of 1,467 candidates, 382 channels passed: 237 found by search and 167 by the rosters, 22 of them by both. A capture–recapture estimate (Chapman 1951) puts the eligible population at about 1,737 channels (95% CI 1,123–2,352). C4 changed the cohort most: lowering it to 5,000 subscribers gives 472 channels, and raising it to 100,000 gives 230.

**Streams.** From the cohort, we collected every public, completed live stream in the Gaming category that started between 2025-12-01 and 2026-12-01 (JST) and had a chat replay. Members-only, private and deleted streams were excluded.

**References**

- Chapman, D. G. (1951). Some properties of the hypergeometric distribution with applications to zoological sample censuses. _University of California Publications in Statistics_, 1, 131–160.
- Efstratiou, A. (2025). On YouTube Search API use in research. _Proceedings of the ACM Internet Measurement Conference (IMC 2025)_.
- Ledwich, M., & Zaitsev, A. (2019). Algorithmic extremism: Examining YouTube's rabbit hole of radicalization. arXiv:1912.11211.
- Rieder, B., Padilla, & Coromina, Ò. (2025). Forgetful by design? _Information, Communication & Society_.

---

## Notes for the Authors (Not Part of the Paper Text)

- Complete and check the references before submission (for example, the author names and DOI of Rieder et al. 2025).
- If space allows, mention these limitations: the cohort is fixed by activity in the 180 days before 2026-11-24, so channels active only earlier in the collection window are missing; the 15-minute minimum is not applied to collected streams.
- Take the final stream counts from the exported dataset's `MANIFEST.json`.
