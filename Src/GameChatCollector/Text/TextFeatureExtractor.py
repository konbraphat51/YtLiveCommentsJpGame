"""Derives searchable text features of a chat message: normalized text, Sudachi tokens, length and emoji count."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from sudachipy import Dictionary

REPEAT_PATTERN = re.compile(r"(.)\1{3,}")
SHORTCODE_PATTERN = re.compile(r":[^:\s]+:")


@dataclass(frozen=True)
class TextFeatures:
    """Features of one message text."""

    text_norm: str
    tokens: tuple[str, ...]
    char_len: int


def normalize_text(text: str) -> str:
    """NFKC, lowercase, and runs of four or more identical characters collapsed to three (wwwww -> www)."""
    return REPEAT_PATTERN.sub(lambda m: m.group(1) * 3, unicodedata.normalize("NFKC", text).lower())


class TextFeatureExtractor:
    """Tokenizes with SudachiPy (split mode C, normalized forms); emoji shortcodes are not tokenized."""

    def __init__(self) -> None:
        """Loads the Sudachi core dictionary."""
        self._tokenizer = Dictionary().tokenizer(mode="C")

    def extract(self, text: str) -> TextFeatures:
        """Returns the features of a message text (with emoji as :shortcode:)."""
        norm = normalize_text(text)
        plain = SHORTCODE_PATTERN.sub(" ", norm).strip()
        tokens = tuple(m.normalized_form() for m in self._tokenizer.tokenize(plain) if m.normalized_form().strip()) if plain else ()
        return TextFeatures(norm, tokens, len(text))
