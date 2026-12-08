# C6 Channel Type Checklist

This checklist is used to decide criterion C6 (channel type) by hand. Under policy 1.1.0 a decision is needed for every candidate that passes C1–C5 (`review_all`, see [ChannelPolicy.md](ChannelPolicy.md)). Under 1.0.0 only flagged candidates needed one.

- Japanese version: [ChannelTypeChecklist.ja.md](ChannelTypeChecklist.ja.md)

## When a Decision Is Needed

Flags are hints for the reviewer, not decisions. `ChannelTypeScreener` raises a flag when the channel title or handle contains a keyword from `channel_type.clip_keywords` or `channel_type.official_keywords` in `Config/ChannelPolicy.yaml`. The flag `no_game_card` appears when none of at least 3 sampled streams had a game card (a strong hint for question 0). A channel marked `madeForKids` fails C6 automatically, because chat is disabled on its videos.

## Questions (answer in order; the first "yes" decides)

0. **Not video games?** Are most of the channel's Gaming-category streams _not_ of video games (for example stock trading, football talk, prize crane games, pachinko or pachislot)? Check the recent streams. A missing game card alone is no reason, because some game streamers seldom set it. → `FAIL` with reason `Q0: not video games`
1. **Clip or re-upload channel?** Are most of the uploads edited excerpts of _another_ person's streams (切り抜き), re-uploads or compilations? → `FAIL`
2. **Company, publisher or team channel?** Is the channel run by a game publisher, platform, media company or esports team to promote products or events, rather than by an individual streamer or a VTuber talent? → `FAIL`
   - The talent channels of a VTuber agency (for example, an individual member's channel) are **not** company channels. The agency's own group channel is a company channel.
3. **Otherwise** (an individual streamer, a VTuber talent or a creator unit whose live streams are its own content) → `PASS`

Use only public information: the channel page, the "About" text and the most recent uploads. Do not use the subscriber count or popularity.

## Logging the Decision

Add one row to `Config/ChannelTypeReviews.csv`:

| Column        | Content                                                                     |
| ------------- | --------------------------------------------------------------------------- |
| `channel_id`  | `UC…`                                                                       |
| `decision`    | `PASS` or `FAIL`                                                            |
| `reason`      | The question number and a short reason, for example `Q2: publisher channel` |
| `reviewer`    | Reviewer's name or initials                                                 |
| `reviewed_at` | `YYYY-MM-DD`                                                                |

Then run `uv run collector channels apply-reviews --reference-date <date>` and `uv run collector channels report --reference-date <date>`.
