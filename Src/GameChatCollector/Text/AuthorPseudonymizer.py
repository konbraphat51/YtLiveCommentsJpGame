"""Replaces commenter channel IDs with a keyed hash so derived data never holds the real ID."""

from __future__ import annotations

import hashlib
import hmac


class AuthorPseudonymizer:
    """HMAC-SHA256 of the channel ID with a secret from .env (AUTHOR_HASH_SECRET); stable across videos."""

    def __init__(self, secret: str) -> None:
        """Creates a pseudonymizer; the secret must stay out of version control."""
        if len(secret) < 16:
            raise ValueError("AUTHOR_HASH_SECRET must be at least 16 characters")
        self._key = secret.encode("utf-8")

    def pseudonymize(self, channel_id: str | None) -> str | None:
        """Returns the author key (first 32 hex digits), or None when the item has no author."""
        if not channel_id:
            return None
        return hmac.new(self._key, channel_id.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
