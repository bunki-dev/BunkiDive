"""Executor: normalised coordinates -> real mouse/keyboard via pyautogui.

Coordinate mapping is pure and unit-tested, including multi-monitor
offsets. DPI note: pyautogui works in physical pixels on Windows when
the process is DPI-aware; if clicks land offset at 125%/150% scaling,
set the app's DPI awareness (see README) or run display scaling at 100%
for the target monitor. Background mode (acting without moving the real
pointer, like Freefall on macOS) is out of scope for v1.
"""
from __future__ import annotations

from .grammar import Command


def to_pixels(x_norm: int, y_norm: int, mon_left: int, mon_top: int,
              mon_width: int, mon_height: int) -> tuple[int, int]:
    """Map 0-1000 normalised coords to absolute screen pixels."""
    if mon_width <= 0 or mon_height <= 0:
        raise ValueError("monitor size must be positive")
    x = mon_left + round(x_norm / 1000 * (mon_width - 1))
    y = mon_top + round(y_norm / 1000 * (mon_height - 1))
    return x, y


class DryRunExecutor:
    """Records what would happen; touches nothing. The default."""

    def __init__(self):
        self.actions: list[str] = []

    def execute(self, cmd: Command, frame=None) -> str:
        desc = f"[dry-run] {cmd}"
        self.actions.append(desc)
        return desc


class PyAutoGuiExecutor:
    def __init__(self):
        try:
            import pyautogui
        except ImportError as exc:
            raise RuntimeError(
                "pyautogui is not installed — run: "
                "pip install 'bunkidive[control]'"
            ) from exc
        pyautogui.FAILSAFE = True   # slam mouse to a corner to abort
        pyautogui.PAUSE = 0.05
        self._gui = pyautogui

    def execute(self, cmd: Command, frame=None) -> str:
        gui = self._gui
        mon = dict(
            mon_left=getattr(frame, "monitor_left", 0),
            mon_top=getattr(frame, "monitor_top", 0),
            mon_width=getattr(frame, "monitor_width", 0) or gui.size()[0],
            mon_height=getattr(frame, "monitor_height", 0) or gui.size()[1],
        )
        if cmd.verb == "click":
            x, y = to_pixels(cmd.args[0], cmd.args[1], **mon)
            gui.click(x, y)
            return f"clicked ({x}, {y})"
        if cmd.verb == "drag":
            x1, y1 = to_pixels(cmd.args[0], cmd.args[1], **mon)
            x2, y2 = to_pixels(cmd.args[2], cmd.args[3], **mon)
            gui.moveTo(x1, y1)
            gui.dragTo(x2, y2, duration=0.4, button="left")
            return f"dragged ({x1}, {y1}) -> ({x2}, {y2})"
        if cmd.verb == "type":
            gui.typewrite(cmd.args[0], interval=0.01)
            return f"typed {len(cmd.args[0])} chars"
        if cmd.verb == "press":
            gui.press(cmd.args[0])
            return f"pressed {cmd.args[0]}"
        if cmd.verb == "scroll":
            gui.scroll(-cmd.args[0])  # grammar: positive = down
            return f"scrolled {cmd.args[0]}"
        if cmd.verb == "open":
            target = str(cmd.args[0])
            if target.lower().startswith(("http://", "https://")):
                import webbrowser
                webbrowser.open(target)
                return f"opened {target}"
            import os
            os.startfile(target)  # Windows app opener; instant-only verb
            return f"opened {target}"
        if cmd.verb == "wait":
            import time
            time.sleep(cmd.args[0])
            return f"waited {cmd.args[0]}s"
        return f"no-op {cmd.verb}"
