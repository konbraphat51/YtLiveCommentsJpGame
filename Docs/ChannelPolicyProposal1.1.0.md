# Channel Policy 1.1.0 Proposal

> Accepted on 2026-12-08: every item (P1–P6) was accepted and is in force as policy 1.1.0 ([ChannelPolicy.md](ChannelPolicy.md)).

This is a proposal, not the policy in force. Policy 1.0.0 ([ChannelPolicy.md](ChannelPolicy.md)) stays in force until the project owner accepts these changes. Then `Config/ChannelPolicy.yaml`, `ChannelPolicy.md` and `policy_version` are updated together.

- Japanese version: [ChannelPolicyProposal1.1.0.ja.md](ChannelPolicyProposal1.1.0.ja.md)
- Evidence: the first cohort (policy 1.0.0, reference date 2026-11-24, 248 channels), ChannelPolicy.md section 8

## Summary

| #   | Topic                           | Proposal                                                                                     | Changes the 2026-11-24 cohort? |
| --- | ------------------------------- | -------------------------------------------------------------------------------------------- | ------------------------------ |
| P1  | Channels without game cards     | New review flag: `game_card_share = 0` sends a channel to the C6 review queue                | Up to 11 channels reviewed     |
| P2  | Crane-game and pachinko streams | Out of scope ("game" means a video game); excluded through the C6 review                     | Included in P1                 |
| P3  | C6 review scope                 | Review every cohort channel against the checklist, not only keyword-flagged ones             | About 250 decisions            |
| P4  | C4 threshold                    | Keep 10,000 subscribers; keep reporting sensitivity                                          | No                             |
| P5  | C5                              | Keep as a cheap guard; report its low selectivity                                            | No                             |
| P6  | Frame coverage                  | Add a roster CSV source (an agency or VTuber list) to estimate coverage by capture–recapture | No (new candidates only)       |

## P1: Channels Without Game Cards

**Finding.** `game_card_share` (the share of the C5 sample with a game card) has a median of 1.0. Still, 11 of the 248 cohort channels had no game card on any sampled stream. Examples are a stock-trading channel, a football talk channel, a prize crane-game channel and pachinko channels. They pass C2 and C3 only because they stream in the Gaming category.

**Why not a threshold.** A minimum share would remove genuine game streamers who seldom set the card. At a threshold of 0.2, the 11 channels above drop out. At 0.4 the count rises to 17, and the extra 6 include a major game-streaming VTuber. At 0.5 it rises to 27 and includes another. Card use is a streamer habit, not a property of the content.

**Proposal.** Add a review flag, not a criterion. A channel whose `game_card_share` is 0 (with a sample of at least 3 streams) gets C6 `PENDING` with flag `no_game_card`. The reviewer then applies one new checklist question: "Are most of the channel's Gaming-category streams of video games?" If not, the result is `FAIL` (reason `Q0: not video games`).

## P2: Crane-Game and Pachinko Streams

Prize crane games, pachinko and pachislot are played on physical machines or as gambling. They are not the kind of game this dataset studies, and they have no game card. They are excluded through the P1 question rather than through keyword lists, which would also hit video games about these topics.

## P3: C6 Review Scope

Keyword flags missed a media company (`ファミ通ゲーム実況ch`) and flagged an individual (`狩野英孝【公式チャンネル】`). Keyword lists cannot be complete. Reviewing every cohort channel costs about 250 short decisions per cohort, once. Later cohorts review only new channels, because a C6 decision is stable (it has a 180-day cooldown).

## P4: C4 Threshold

C4 changes the cohort most (5k → 339, 10k → 253, 20k → 189 channels). 10,000 follows the closest precedents and marks an established community. Lowering it would add many channels whose chat is too small for per-game analysis. Keep it, and keep size bands available as an analysis filter.

## P5: C5

334 of 370 measured channels had chat replay on every sampled stream, and only 5 fell below 0.50. C5 rarely binds, but it is cheap (no quota) and protects against channels that disable replay. Keep it unchanged.

## P6: Frame Coverage

All 1,274 candidates came from the search frame, so its coverage of the population is unknown. Add one roster source in `Config/ChannelCandidates.csv` (for example, the talent lists of major VTuber agencies). The overlap between the two sources gives a capture–recapture estimate of coverage. Inclusion is still decided only by C1–C6.

## Decisions Needed

1. Accept or reject each of P1–P6.
2. For P3: who reviews (the owner, or Claude by delegation as on 2026-12-07)?
3. For P6: which roster to use.
