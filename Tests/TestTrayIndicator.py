"""Tests of the tray status mapping, icon drawing and UI text localization (no tray is shown)."""

from __future__ import annotations

from GameChatCollector.Operations.DaemonLoop import DaemonPhase, DaemonStatus
from GameChatCollector.Ui.TrayIcons import COLORS, SIZE, TrayState, draw_icon
from GameChatCollector.Ui.TrayIndicator import TOOLTIP_LIMIT, describe_status
from GameChatCollector.Ui.UiText import UiText


def test_running_status_names_the_stage_and_cycle() -> None:
    state, tooltip = describe_status(DaemonStatus(DaemonPhase.RUNNING, 3, "chat"), UiText("en"))
    assert state is TrayState.RUNNING
    assert tooltip == "GameChatCollector: Collecting: chat (cycle 3)"


def test_a_blocked_stage_turns_the_icon_orange_until_stopped() -> None:
    state, tooltip = describe_status(DaemonStatus(DaemonPhase.WAITING, 2, blocked_stages=("metadata",)), UiText("ja"))
    assert state is TrayState.BLOCKED
    assert "一時停止中: metadata" in tooltip
    assert describe_status(DaemonStatus(DaemonPhase.STOPPED, 2, blocked_stages=("metadata",)), UiText("en"))[0] is TrayState.STOPPED


def test_tooltips_fit_the_windows_limit() -> None:
    status = DaemonStatus(DaemonPhase.RUNNING, 1, "x" * 200, blocked_stages=("metadata", "chat", "frames"))
    assert len(describe_status(status, UiText("en"))[1]) <= TOOLTIP_LIMIT


def test_each_state_is_drawn_in_its_colour() -> None:
    for state in TrayState:
        image = draw_icon(state)
        assert image.size == (SIZE, SIZE)
        # a point on the ring, away from the white symbol
        assert image.getpixel((SIZE // 2, 6))[:3] == COLORS[state]


def test_unknown_language_follows_the_system_and_falls_back_to_english() -> None:
    assert UiText("auto").language in ("en", "ja")
    assert UiText("ja").get("stop") == "収集を停止"


def test_restart_item_is_localized() -> None:
    assert UiText("en").get("restart") == "Restart collector"
    assert UiText("ja").get("restart") == "再起動"


def test_restart_runs_the_script_in_hidden_powershell() -> None:
    from GameChatCollector.DaemonCli import RESTART_SCRIPT, build_restart_command

    command = build_restart_command(RESTART_SCRIPT)
    assert command[0] == "powershell.exe"
    assert command[-2:] == ["-File", str(RESTART_SCRIPT)]
    assert RESTART_SCRIPT.exists()
