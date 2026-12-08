"""Evidence extractors: each turns one kind of stored metadata (manual labels, chapters, game card, title) into Evidence."""

from __future__ import annotations

import csv
import re
from abc import ABC, abstractmethod
from collections import Counter
from pathlib import Path

from GameChatCollector.Attribution.GameResolver import STOP_WORDS, GameResolver, normalize_alias
from GameChatCollector.Domain.Attribution import AttributionSource, Evidence, LabelType
from GameChatCollector.Domain.Video import Video
from GameChatCollector.Storage.VisionRepository import VisionRepository
from GameChatCollector.Vision.BinAggregator import BinAggregator

BRACKET_PATTERN = re.compile(r"[【\[［〖「『]([^】\]］〗」』]{1,60})[】\]］〗」』]")
HASHTAG_PATTERN = re.compile(r"[#＃]([^\s#＃【】\[\]「」『』]{1,40})")
SPLIT_PATTERN = re.compile(r"\s*[/／|｜×&＆・,、]\s*|\s+")
CHAPTER_PATTERN = re.compile(r"^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*[-–—:：]?\s*(.+?)\s*$")
# confidence of each source when it resolves a game (Docs/SystemDesign.md section 5.1)
CONFIDENCE = {AttributionSource.MANUAL: 1.0, AttributionSource.CHAPTER: 0.9, AttributionSource.GAME_CARD: 0.85, AttributionSource.TITLE: 0.6}


def extract_title_tokens(title: str) -> list[str]:
    """Returns candidate game names from a title: bracket contents (whole and split) and hashtags, in order of appearance."""
    tokens: list[str] = []
    for match in BRACKET_PATTERN.finditer(title):
        inner = match.group(1).strip()
        tokens.append(inner)
        tokens += [p for p in SPLIT_PATTERN.split(inner) if p and p != inner]
    tokens += HASHTAG_PATTERN.findall(title)
    return tokens


class EvidenceExtractor(ABC):
    """Produces evidence for one video from stored data only (no network, no paid calls)."""

    @abstractmethod
    def extract(self, video: Video) -> list[Evidence]:
        """Returns the evidence this source has for the video."""


class ManualEvidenceExtractor(EvidenceExtractor):
    """Human annotations from Config/ManualSegments.csv (video_id, start_ms, end_ms, label_type, game_id, note)."""

    def __init__(self, path: Path) -> None:
        """Loads the annotation file; a missing file means no annotations."""
        self._rows: dict[str, list[Evidence]] = {}
        if not path.exists():
            return
        with path.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                label = LabelType(row["label_type"].strip())
                evidence = Evidence(AttributionSource.MANUAL, label, (row.get("game_id") or "").strip() or None, 1.0, (row.get("note") or "manual").strip(), int(row["start_ms"]), int(row["end_ms"]))
                self._rows.setdefault(row["video_id"].strip(), []).append(evidence)

    def extract(self, video: Video) -> list[Evidence]:
        """Returns the annotated segments of the video."""
        return list(self._rows.get(video.video_id, []))


class ChapterEvidenceExtractor(EvidenceExtractor):
    """Description timestamps ("1:02:03 マリオカート8DX"); used only when at least one chapter names a known game."""

    def __init__(self, resolver: GameResolver) -> None:
        """Creates the extractor."""
        self._resolver = resolver

    @staticmethod
    def parse_chapters(description: str) -> list[tuple[int, str]]:
        """Returns (offset_ms, label) of timestamp lines, if they start at 0:00 and increase (YouTube's chapter rule)."""
        chapters: list[tuple[int, str]] = []
        for line in description.splitlines():
            match = CHAPTER_PATTERN.match(line)
            if match:
                hours, minutes, seconds, label = int(match.group(1) or 0), int(match.group(2)), int(match.group(3)), match.group(4)
                chapters.append((((hours * 60 + minutes) * 60 + seconds) * 1000, label))
        if len(chapters) < 2 or chapters[0][0] != 0 or any(b[0] <= a[0] for a, b in zip(chapters, chapters[1:], strict=False)):
            return []
        return chapters

    def resolve_label(self, label: str) -> str | None:
        """Resolves a chapter label as a whole, then by its bracket and split tokens."""
        match = self._resolver.resolve(label)
        if match:
            return match.game_id
        for token in extract_title_tokens(label) + SPLIT_PATTERN.split(label):
            token_match = self._resolver.resolve(token)
            if token_match:
                return token_match.game_id
        return None

    def extract(self, video: Video) -> list[Evidence]:
        """Returns one evidence per chapter, or nothing if no chapter resolves to a game."""
        chapters = self.parse_chapters(video.description)
        end = video.duration_ms
        if not chapters or end is None:
            return []
        resolved = [(start, label, self.resolve_label(label)) for start, label in chapters if start < end]
        if not any(game_id for _, _, game_id in resolved):
            return []
        evidence: list[Evidence] = []
        for index, (start, label, game_id) in enumerate(resolved):
            stop = resolved[index + 1][0] if index + 1 < len(resolved) else end
            label_type = LabelType.GAME if game_id else LabelType.NON_GAME
            evidence.append(Evidence(AttributionSource.CHAPTER, label_type, game_id, CONFIDENCE[AttributionSource.CHAPTER], label, start, stop))
        return evidence


class GameCardEvidenceExtractor(EvidenceExtractor):
    """The game card of the watch page; covers the whole video."""

    def extract(self, video: Video) -> list[Evidence]:
        """Returns the card as whole-video evidence."""
        if not video.game_card_channel_id:
            return []
        return [Evidence(AttributionSource.GAME_CARD, LabelType.GAME, f"yt:{video.game_card_channel_id}", CONFIDENCE[AttributionSource.GAME_CARD], video.game_card_title or "")]


class TitleEvidenceExtractor(EvidenceExtractor):
    """Bracket and hashtag tokens of the title resolved through the alias dictionary; also counts unresolved tokens."""

    def __init__(self, resolver: GameResolver) -> None:
        """Creates the extractor."""
        self._resolver = resolver
        self.unresolved: Counter[str] = Counter()

    def extract(self, video: Video) -> list[Evidence]:
        """Returns the first resolved token as whole-video evidence."""
        tokens = extract_title_tokens(video.title)
        for token in tokens:
            match = self._resolver.resolve(token)
            if match:
                return [Evidence(AttributionSource.TITLE, LabelType.GAME, match.game_id, CONFIDENCE[AttributionSource.TITLE], token)]
        self.unresolved.update(key for token in tokens if (key := normalize_alias(token)) not in STOP_WORDS and len(key) >= 2)
        return []


class VisionEvidenceExtractor(EvidenceExtractor):
    """Stored frame judgments aggregated per bin; reads the catalog only, so re-attribution never costs money."""

    def __init__(self, repository: VisionRepository, aggregator: BinAggregator, model: str, prompt_version: str) -> None:
        """Creates the extractor for the judgments of one model and prompt version."""
        self._repository = repository
        self._aggregator = aggregator
        self._model = model
        self._prompt_version = prompt_version

    def extract(self, video: Video) -> list[Evidence]:
        """Returns ranged VISION evidence, or nothing if the video has no judgments or no duration."""
        if not video.duration_ms:
            return []
        return self._aggregator.aggregate(video.duration_ms, self._repository.list_judgments(video.video_id, self._model, self._prompt_version))
