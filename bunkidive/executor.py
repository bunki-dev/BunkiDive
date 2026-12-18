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


class AmbiguousTarget(Exception):
    """Semantic label matched several elements equally well — ask."""

    def __init__(self, query: str, candidates):
        self.query = query
        self.candidates = list(candidates)
        names = ", ".join(
            f'"{c.label}"' for c in self.candidates[:5])
        super().__init__(
            f'"{query}" matches more than one element ({names}) — '
            f"which one did you mean?")


class TargetNotFound(Exception):
    def __init__(self, query: str, mode: str):
        self.query = query
        super().__init__(
            f'I couldn\'t find "{query}" in the {mode} elements — '
            f"it may not be on screen yet.")


class ModeExecutor:
    """Routes semantic verbs to browser/program backends, everything
    else to the base (vision) executor.

    Resolution happens against a fresh snapshot at execute time.
    In dry-run/guide mode elements are still resolved (read-only) so
    the narration/target ring are real, but no mutating backend call
    is made. Password fills are refused here too — defence in depth
    behind the safety gate.
    """

    def __init__(self, base, browser=None, program=None,
                 dry_run: bool = True):
        self.base = base
        self.browser = browser
        self.program = program
        self.dry_run = dry_run
        self.actions: list[str] = []
        self.last_element = None      # for UI highlight ring

    # -- helpers ---------------------------------------------------------
    def _resolve(self, backend, query: str, mode: str, role=None):
        from .semantic import resolve
        elements = backend.snapshot()
        res = resolve(elements, query, role=role)
        if res.status == "ambiguous":
            raise AmbiguousTarget(query, res.candidates)
        if res.element is None:
            raise TargetNotFound(query, mode)
        self.last_element = res.element
        return res.element

    def _record(self, desc: str) -> str:
        self.actions.append(desc)
        return desc

    def execute(self, cmd: Command, frame=None) -> str:
        verb = cmd.verb
        browser_verbs = ("click_text", "fill_label", "goto",
                         "extract_text", "tab_new", "tab_close",
                         "tab_back")
        program_verbs = ("click_control", "set_text", "menu",
                         "focus_window", "close_app", "shortcut")
        if verb in browser_verbs and self.browser is not None:
            return self._browser(cmd, frame)
        if verb in program_verbs and self.program is not None:
            return self._program(cmd, frame)
        if verb in browser_verbs + program_verbs:
            # No backend: degrade to vision where a sane mapping exists.
            if verb == "goto":
                return self.base.execute(
                    Command("open", (cmd.args[0],)), frame)
            if verb == "tab_new":
                return self.base.execute(
                    Command("shortcut", ("ctrl+t",)), frame) \
                    if hasattr(self.base, "execute") else "no-op"
            if verb == "tab_close":
                return self._hotkey("ctrl+w", frame)
            if verb == "tab_back":
                return self._hotkey("alt+left", frame)
            if verb == "shortcut":
                return self._hotkey(cmd.args[0], frame)
            raise TargetNotFound(
                str(cmd.args[0]) if cmd.args else verb,
                "browser" if verb in browser_verbs else "program")
        return self.base.execute(cmd, frame)

    def _hotkey(self, keys: str, frame=None) -> str:
        if self.dry_run:
            return self._record(f"[dry-run] shortcut {keys}")
        gui = getattr(self.base, "_gui", None)
        if gui is None:
            return self._record(f"[dry-run] shortcut {keys}")
        gui.hotkey(*keys.split("+"))
        return self._record(f"pressed {keys}")

    def _browser(self, cmd: Command, frame) -> str:
        b = self.browser
        if cmd.verb == "goto":
            if self.dry_run:
                return self._record(f"[dry-run] goto {cmd.args[0]}")
            return self._record(b.goto(cmd.args[0]))
        if cmd.verb == "tab_new":
            return self._record("[dry-run] new tab" if self.dry_run
                                else b.tab_new())
        if cmd.verb == "tab_close":
            return self._record("[dry-run] close tab" if self.dry_run
                                else b.tab_close())
        if cmd.verb == "tab_back":
            return self._record("[dry-run] back" if self.dry_run
                                else b.tab_back())
        if cmd.verb == "extract_text":
            query = cmd.args[0] if cmd.args else ""
            text = b.extract_text(query)
            return self._record(f"read text: {text[:300]}")
        if cmd.verb == "click_text":
            el = self._resolve(b, cmd.args[0], "browser")
            if self.dry_run:
                return self._record(
                    f'[dry-run] click "{el.label}" at {el.centre}')
            return self._record(b.click(el))
        if cmd.verb == "fill_label":
            el = self._resolve(b, cmd.args[0], "browser", role="textbox")
            if (el.attrs or {}).get("type") == "password":
                raise ValueError("refusing to fill a password field")
            if self.dry_run:
                return self._record(
                    f'[dry-run] fill "{el.label}" '
                    f"({len(cmd.args[1])} chars)")
            return self._record(b.fill(el, cmd.args[1]))
        return self._record(f"no-op {cmd.verb}")

    def _program(self, cmd: Command, frame) -> str:
        pr = self.program
        if cmd.verb == "focus_window":
            return self._record(
                f"[dry-run] focus {cmd.args[0]}" if self.dry_run
                else pr.focus_window(cmd.args[0]))
        if cmd.verb == "close_app":
            return self._record(
                f"[dry-run] close {cmd.args[0]}" if self.dry_run
                else pr.close_app(cmd.args[0]))
        if cmd.verb == "menu":
            return self._record(
                f"[dry-run] menu {cmd.args[0]}" if self.dry_run
                else pr.menu(cmd.args[0]))
        if cmd.verb == "shortcut":
            if self.dry_run:
                return self._record(f"[dry-run] shortcut {cmd.args[0]}")
            return self._record(pr.shortcut(cmd.args[0]))
        if cmd.verb == "click_control":
            el = self._resolve(pr, cmd.args[0], "program")
            if self.dry_run:
                return self._record(
                    f'[dry-run] click control "{el.label}" at {el.centre}')
            return self._record(pr.click(el))
        if cmd.verb == "set_text":
            el = self._resolve(pr, cmd.args[0], "program", role="textbox")
            if (el.attrs or {}).get("is_password"):
                raise ValueError("refusing to set a password control")
            if self.dry_run:
                return self._record(
                    f'[dry-run] set "{el.label}" ({len(cmd.args[1])} chars)')
            return self._record(pr.set_text(el, cmd.args[1]))
        return self._record(f"no-op {cmd.verb}")
