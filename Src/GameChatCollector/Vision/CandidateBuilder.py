"""Builds the candidate games offered to the vision model for a video."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable

from GameChatCollector.Domain.Video import Video
from GameChatCollector.Domain.Vision import VisionCandidate

CANDIDATE_COUNT = 8
USUAL_GAMES_PER_CHANNEL = 3
COMMON_POOL_SIZE = 40


class CandidateBuilder:
    """Game card and title/chapter games first, then the channel's usual games, padded with common games."""

    def __init__(self, titles: dict[str, str], videos: Iterable[Video], resolve_games: Callable[[Video], list[str]], size: int = CANDIDATE_COUNT) -> None:
        """Creates the builder.

        Args:
            titles: Display title by game ID.
            videos: Tracked videos; their game cards give each channel's usual games and the common games.
            resolve_games: Game IDs that the title and chapters of a video resolve to.
            size: Number of candidates (at most 8, one per answer letter).
        """
        self._titles = titles
        self._resolve_games = resolve_games
        self._size = size
        self._channel_counts: dict[str, Counter[str]] = defaultdict(Counter)
        self._global_counts: Counter[str] = Counter()
        for video in videos:
            if video.game_card_channel_id:
                game_id = f"yt:{video.game_card_channel_id}"
                self._channel_counts[video.channel_id][game_id] += 1
                self._global_counts[game_id] += 1

    def build(self, video: Video) -> tuple[VisionCandidate, ...]:
        """Returns the shuffled candidates of a video; the order is fixed per video so batches are reproducible."""
        required = ([f"yt:{video.game_card_channel_id}"] if video.game_card_channel_id else []) + self._resolve_games(video)
        required = list(dict.fromkeys(required))
        usual = [g for g, _ in self._channel_counts[video.channel_id].most_common(USUAL_GAMES_PER_CHANNEL) if g not in required]
        fillers = [g for g, _ in self._global_counts.most_common(COMMON_POOL_SIZE) if g not in required and g not in usual]
        rng = random.Random(video.video_id)
        rng.shuffle(fillers)
        chosen = (required + usual + fillers)[: self._size]
        rng.shuffle(chosen)
        return tuple(VisionCandidate(game_id, self._titles.get(game_id) or (video.game_card_title if game_id == f"yt:{video.game_card_channel_id}" else None) or game_id) for game_id in chosen)
