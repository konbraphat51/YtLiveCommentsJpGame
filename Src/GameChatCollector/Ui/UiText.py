"""Localized in-UI strings (English by default, Japanese supported)."""

from __future__ import annotations

import locale

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "app": "GameChatCollector",
        "running": "Collecting: {stage} (cycle {cycle})",
        "waiting": "Waiting for the next cycle (cycle {cycle} done)",
        "blocked": "Backing off: {stages}",
        "stopped": "Stopped",
        "starting": "Starting",
        "open_log": "Open log",
        "stop": "Stop collecting",
        "restart": "Restart collector",
    },
    "ja": {
        "app": "GameChatCollector",
        "running": "収集中: {stage}（サイクル {cycle}）",
        "waiting": "次のサイクルを待機中（サイクル {cycle} 完了）",
        "blocked": "一時停止中: {stages}",
        "stopped": "停止",
        "starting": "起動中",
        "open_log": "ログを開く",
        "stop": "収集を停止",
        "restart": "再起動",
    },
}


def resolve_language(requested: str) -> str:
    """Returns "en" or "ja": the requested language, or the system locale when requested is "auto"."""
    if requested in TEXTS:
        return requested
    name = (locale.getlocale()[0] or "").lower()
    return "ja" if name.startswith(("ja", "japanese")) else "en"


class UiText:
    """Looks up and formats strings of one language."""

    def __init__(self, language: str) -> None:
        """Creates the lookup for "en", "ja" or "auto"."""
        self.language = resolve_language(language)

    def get(self, key: str, **values: object) -> str:
        """Returns the string for key, formatted with values; missing keys fall back to English."""
        template = TEXTS[self.language].get(key, TEXTS["en"][key])
        return template.format(**values)
