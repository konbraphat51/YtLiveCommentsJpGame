"""Draws the tray icon images: one colour and symbol per daemon state."""

from __future__ import annotations

from enum import StrEnum

from PIL import Image, ImageDraw

SIZE = 64


class TrayState(StrEnum):
    """States the tray icon distinguishes."""

    STARTING = "STARTING"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    BLOCKED = "BLOCKED"
    STOPPED = "STOPPED"


COLORS: dict[TrayState, tuple[int, int, int]] = {
    TrayState.STARTING: (120, 120, 120),
    TrayState.RUNNING: (34, 160, 70),
    TrayState.WAITING: (40, 110, 200),
    TrayState.BLOCKED: (230, 140, 20),
    TrayState.STOPPED: (120, 120, 120),
}
WHITE = (255, 255, 255, 255)


def draw_icon(state: TrayState) -> Image.Image:
    """Returns a 64x64 icon: a filled circle in the state colour with a white symbol (play, pause, ! or square)."""
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((2, 2, SIZE - 2, SIZE - 2), fill=(*COLORS[state], 255))
    if state is TrayState.RUNNING:
        draw.polygon([(24, 18), (24, 46), (47, 32)], fill=WHITE)
    elif state is TrayState.WAITING:
        draw.rectangle((21, 19, 28, 45), fill=WHITE)
        draw.rectangle((36, 19, 43, 45), fill=WHITE)
    elif state is TrayState.BLOCKED:
        draw.rectangle((28, 14, 36, 38), fill=WHITE)
        draw.rectangle((28, 43, 36, 51), fill=WHITE)
    else:
        draw.rectangle((22, 22, 42, 42), fill=WHITE)
    return image
