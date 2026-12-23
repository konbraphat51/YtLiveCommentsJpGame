"""System-tray icon that shows whether the collector daemon is collecting, waiting, backing off or stopped."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from GameChatCollector.Operations.DaemonLoop import DaemonPhase, DaemonStatus
from GameChatCollector.Ui.TrayIcons import TrayState, draw_icon
from GameChatCollector.Ui.UiText import UiText

# Windows limits tray tooltips to 127 characters
TOOLTIP_LIMIT = 127


def describe_status(status: DaemonStatus, text: UiText) -> tuple[TrayState, str]:
    """Maps a daemon status to the icon state and the tooltip line."""
    if status.phase is DaemonPhase.STOPPED:
        state, line = TrayState.STOPPED, text.get("stopped")
    elif status.phase is DaemonPhase.RUNNING:
        state, line = TrayState.RUNNING, text.get("running", stage=status.stage or "", cycle=status.cycle)
    else:
        state, line = TrayState.WAITING, text.get("waiting", cycle=status.cycle)
    if status.blocked_stages and status.phase is not DaemonPhase.STOPPED:
        state = TrayState.BLOCKED
        line += " / " + text.get("blocked", stages=", ".join(status.blocked_stages))
    return state, f"{text.get('app')}: {line}"[:TOOLTIP_LIMIT]


class TrayIndicator:
    """Owns the pystray icon; update() is the DaemonLoop observer."""

    def __init__(self, text: UiText, log_path: Path, on_stop: Callable[[], None], on_restart: Callable[[], None] | None = None) -> None:
        """Creates the icon (not yet shown).

        Args:
            text: Localized strings.
            log_path: File opened by the "Open log" menu item.
            on_stop: Called by the "Stop collecting" menu item.
            on_restart: Called by the "Restart" menu item; the item is hidden when None.
        """
        import pystray  # imported here so that headless machines can run the daemon without a tray

        self._text = text
        self._log_path = log_path
        self._on_stop = on_stop
        self._on_restart = on_restart
        items = [pystray.MenuItem(text.get("open_log"), self._open_log)]
        if on_restart is not None:
            items.append(pystray.MenuItem(text.get("restart"), self._restart))
        items.append(pystray.MenuItem(text.get("stop"), self._stop))
        menu = pystray.Menu(*items)
        self._icon: Any = pystray.Icon("GameChatCollector", draw_icon(TrayState.STARTING), f"{text.get('app')}: {text.get('starting')}", menu)
        self._state = TrayState.STARTING

    def start(self) -> None:
        """Shows the icon; its message loop runs in a background thread."""
        self._icon.run_detached()

    def update(self, status: DaemonStatus) -> None:
        """Redraws the icon and tooltip for a new daemon status."""
        state, tooltip = describe_status(status, self._text)
        if state is not self._state:
            self._icon.icon = draw_icon(state)
            self._state = state
        self._icon.title = tooltip

    def close(self) -> None:
        """Removes the icon from the tray."""
        self._icon.stop()

    def _open_log(self) -> None:
        """Opens the daemon log with the default program (Windows only)."""
        if hasattr(os, "startfile") and self._log_path.exists():
            os.startfile(self._log_path)

    def _stop(self) -> None:
        """Asks the daemon to stop after the current stage."""
        self._on_stop()

    def _restart(self) -> None:
        """Asks for a restart of the whole daemon."""
        if self._on_restart is not None:
            self._on_restart()
