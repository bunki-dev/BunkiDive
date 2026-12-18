"""Native Windows program mode via UI Automation (optional extra).

Excel, Word, Explorer and Settings expose their real control tree through
Windows UI Automation, so BunkiDive can click the actual "Save" menu item
instead of hunting pixels. Vision (screen mode) remains the fallback.

This module imports cleanly everywhere: ``pywinauto`` is only imported
lazily inside :class:`PyWinAutoBackend`, and on non-Windows (or without
the extra installed) ``health()`` explains in plain English and
:func:`make_program_backend` returns ``None``.

Safety, enforced here as well as in the deterministic safety gate:

* Password controls (``attrs["is_password"]``) are never read or filled;
  :meth:`set_text` refuses them with ``ValueError``.
* Keyboard shortcuts are an allowlist (:data:`ALLOWED_SHORTCUTS`) --
  no Win+R, no Alt+F4, no arbitrary modifier combos.
* Closing an app only asks it to close (it may prompt to save); nothing
  is force-killed.

:class:`MockProgramBackend` provides the same interface in memory, with
recorded actions, for tests and demos.
"""
from __future__ import annotations

import sys
import time

from .semantic import Element, resolve

__all__ = [
    "ProgramBackend",
    "PyWinAutoBackend",
    "MockProgramBackend",
    "make_program_backend",
    "ALLOWED_SHORTCUTS",
    "validate_shortcut",
]

_INSTALL_HINT = (
    "Program mode is a Windows-only extra: pip install 'bunkidive[program]' "
    "(installs pywinauto). Until then BunkiDive falls back to screen "
    "(vision) mode."
)

# The only keyboard combos program mode may send. Editing/navigation
# basics only -- nothing that opens a shell, run dialog, or closes apps.
ALLOWED_SHORTCUTS = frozenset({
    "ctrl+s", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+y",
    "ctrl+a", "ctrl+f", "ctrl+n", "ctrl+o", "ctrl+p",
    "ctrl+b", "ctrl+i", "ctrl+u",
    "ctrl+home", "ctrl+end",
    "alt+tab",
    "esc", "enter", "tab", "space",
    "up", "down", "left", "right",
    "home", "end", "pageup", "pagedown",
    "backspace", "delete",
})

_KEY_ALIASES = {
    "control": "ctrl",
    "escape": "esc",
    "return": "enter",
    "del": "delete",
    "pgup": "pageup",
    "pgdn": "pagedown",
}
_MODIFIER_ORDER = ("ctrl", "alt", "shift")


def validate_shortcut(keys: str) -> str:
    """Normalise a shortcut (``"Control + S"`` -> ``"ctrl+s"``) or refuse it.

    Raises ``ValueError`` for anything outside :data:`ALLOWED_SHORTCUTS`.
    """
    parts = [p.strip().lower() for p in (keys or "").split("+") if p.strip()]
    parts = [_KEY_ALIASES.get(p, p) for p in parts]
    if not parts:
        raise ValueError("empty shortcut")
    *modifiers, key = parts
    if len(set(modifiers)) != len(modifiers) or any(
        m not in _MODIFIER_ORDER for m in modifiers
    ):
        raise ValueError(f"shortcut not allowed: {keys!r}")
    modifiers.sort(key=_MODIFIER_ORDER.index)
    normalised = "+".join([*modifiers, key])
    if normalised not in ALLOWED_SHORTCUTS:
        raise ValueError(
            f"shortcut not allowed: {keys!r} "
            f"(allowed: {', '.join(sorted(ALLOWED_SHORTCUTS))})"
        )
    return normalised


def _menu_parts(path: str) -> list[str]:
    parts = [p.strip() for p in (path or "").split(">") if p.strip()]
    if not parts:
        raise ValueError('empty menu path; expected e.g. "File > Save"')
    return parts


def _refuse_password(element: Element) -> None:
    if element.is_password:
        raise ValueError(
            "refusing to type into a password control -- credentials are "
            "typed by you, never by the agent"
        )


class ProgramBackend:
    """Interface for native-program backends. Actions return outcome strings."""

    def health(self) -> tuple[bool, str]:
        raise NotImplementedError

    def windows(self) -> list[str]:
        """Titles of open top-level windows."""
        raise NotImplementedError

    def snapshot(self, window: str = "") -> list[Element]:
        """Elements of ``window`` (or the foreground window if unnamed)."""
        raise NotImplementedError

    def click(self, element: Element) -> str:
        raise NotImplementedError

    def set_text(self, element: Element, value: str) -> str:
        """Set a control's text. Must refuse password controls."""
        raise NotImplementedError

    def menu(self, path: str) -> str:
        """Follow a menu path such as ``"File > Save As"``."""
        raise NotImplementedError

    def focus_window(self, name: str) -> str:
        raise NotImplementedError

    def close_app(self, name: str) -> str:
        """Ask an app/window to close (never force-kill)."""
        raise NotImplementedError

    def shortcut(self, keys: str) -> str:
        """Send an allowlisted shortcut; refuse everything else."""
        raise NotImplementedError


# UIA control types -> canonical semantic roles.
_UIA_ROLES = {
    "button": "button",
    "hyperlink": "link",
    "edit": "textbox",
    "checkbox": "checkbox",
    "radiobutton": "radio",
    "combobox": "combobox",
    "menuitem": "menuitem",
    "tabitem": "tab",
    "listitem": "listitem",
    "treeitem": "treeitem",
    "dataitem": "cell",
    "slider": "slider",
    "text": "text",
    "header": "heading",
    "headeritem": "heading",
    "image": "image",
    "window": "window",
    "pane": "pane",
    "document": "document",
    "group": "pane",
    "toolbar": "pane",
    "statusbar": "pane",
    "scrollbar": "slider",
    "progressbar": "pane",
    "calendar": "pane",
    "list": "pane",
    "tree": "pane",
    "table": "pane",
    "datagrid": "pane",
    "menu": "menuitem",
    "menubar": "pane",
    "tab": "tab",
    "tooltip": "text",
    "custom": "pane",
}


class PyWinAutoBackend(ProgramBackend):
    """Real backend: pywinauto over the Windows UI Automation tree.

    Nothing is imported at construction; every method checks health via
    :meth:`_desktop` and raises ``RuntimeError`` with the plain-English
    reason when unavailable. This code path only runs on Windows with
    ``pip install 'bunkidive[program]'``.
    """

    MAX_DEPTH = 6
    MAX_ELEMENTS = 200

    def __init__(self) -> None:
        self._desktop_obj = None
        self._controls: dict[str, object] = {}  # element id -> UIA wrapper
        self._window_title = ""

    # -- plumbing -------------------------------------------------------
    def health(self) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, (
                f"Program mode needs Windows UI Automation; this machine "
                f"is {sys.platform}. " + _INSTALL_HINT
            )
        try:
            import pywinauto  # noqa: F401  (presence check only)
        except ImportError:
            return False, "pywinauto is not installed. " + _INSTALL_HINT
        return True, "Program mode ready: Windows UI Automation via pywinauto."

    def _desktop(self):
        ok, detail = self.health()
        if not ok:
            raise RuntimeError(detail)
        if self._desktop_obj is None:
            from pywinauto import Desktop

            self._desktop_obj = Desktop(backend="uia")
        return self._desktop_obj

    @staticmethod
    def _screen_size() -> tuple[int, int]:
        try:
            import ctypes

            user32 = ctypes.windll.user32  # Windows only; guarded by health
            return max(1, user32.GetSystemMetrics(0)), max(
                1, user32.GetSystemMetrics(1)
            )
        except Exception:  # noqa: BLE001 - fall back, never crash a snapshot
            return 1920, 1080

    def _top_windows(self) -> list:
        windows = []
        for wrapper in self._desktop().windows():
            try:
                title = (wrapper.window_text() or "").strip()
                if title and wrapper.is_visible():
                    windows.append(wrapper)
            except Exception:  # noqa: BLE001 - skip windows that vanish mid-walk
                continue
        return windows

    def _find_window(self, name: str):
        wanted = (name or "").strip().lower()
        windows = self._top_windows()
        for wrapper in windows:  # exact title first
            if wrapper.window_text().strip().lower() == wanted:
                return wrapper
        for wrapper in windows:  # then substring
            if wanted and wanted in wrapper.window_text().strip().lower():
                return wrapper
        return None

    def _foreground_window(self):
        windows = self._top_windows()
        if not windows:
            return None
        try:
            import ctypes

            foreground = ctypes.windll.user32.GetForegroundWindow()
            for wrapper in windows:
                if wrapper.handle == foreground:
                    return wrapper
        except Exception:  # noqa: BLE001
            pass
        return windows[0]

    # -- interface ------------------------------------------------------
    def windows(self) -> list[str]:
        return [w.window_text().strip() for w in self._top_windows()]

    def snapshot(self, window: str = "") -> list[Element]:
        root = self._find_window(window) if window else self._foreground_window()
        if root is None:
            self._controls = {}
            self._window_title = ""
            return []
        title = root.window_text().strip()
        self._window_title = title
        screen_w, screen_h = self._screen_size()
        elements: list[Element] = []
        controls: dict[str, object] = {}

        def walk(wrapper, depth: int) -> None:
            if depth > self.MAX_DEPTH or len(elements) >= self.MAX_ELEMENTS:
                return
            try:
                children = wrapper.children()
            except Exception:  # noqa: BLE001
                children = []
            for child in children:
                if len(elements) >= self.MAX_ELEMENTS:
                    return
                try:
                    info = child.element_info
                    control_type = str(
                        getattr(info, "control_type", "") or ""
                    ).lower().replace(" ", "")
                    name = (child.window_text() or "").strip()
                    rect = child.rectangle()
                    is_password = bool(
                        getattr(child, "is_password", False)
                        if not callable(getattr(child, "is_password", None))
                        else child.is_password()
                    )
                except Exception:  # noqa: BLE001 - a control vanished; skip it
                    continue
                role = _UIA_ROLES.get(control_type, "pane")
                # Keep named controls and anything interactive; unnamed
                # panes/groups are just tree noise for the planner.
                if name or role not in ("pane", "window"):
                    element_id = f"uia-{len(elements)}"
                    attrs: dict = {
                        "window": title,
                        "control_type": control_type,
                        "is_password": is_password,
                    }
                    try:
                        automation_id = getattr(info, "automation_id", "")
                        if automation_id:
                            attrs["automation_id"] = str(automation_id)
                    except Exception:  # noqa: BLE001
                        pass
                    # Password values are never read. Other values are
                    # left unread too -- the planner sees names, and
                    # set_text outcomes never echo what was typed.
                    elements.append(Element(
                        id=element_id,
                        kind="program",
                        role=role,
                        name=name[:200],
                        rect=(
                            round(rect.left / screen_w * 1000),
                            round(rect.top / screen_h * 1000),
                            round(rect.right / screen_w * 1000),
                            round(rect.bottom / screen_h * 1000),
                        ),
                        attrs=attrs,
                    ))
                    controls[element_id] = child
                walk(child, depth + 1)

        walk(root, 0)
        self._controls = controls
        return elements

    def click(self, element: Element) -> str:
        wrapper = self._controls.get(element.id)
        if wrapper is None:
            return (
                f'Could not click "{element.label}": it is not in the '
                "latest snapshot. Take a fresh snapshot."
            )
        # Prefer the UIA Invoke pattern (no mouse movement, works when
        # the control is partly covered); fall back to a real mouse
        # click at the control's centre for controls without Invoke.
        invoke = getattr(wrapper, "invoke", None)
        if callable(invoke):
            try:
                invoke()
                return f'Clicked "{element.label}".'
            except Exception:  # noqa: BLE001 - fall through to mouse click
                pass
        wrapper.click_input()  # type: ignore[attr-defined]
        return f'Clicked "{element.label}".'

    def set_text(self, element: Element, value: str) -> str:
        _refuse_password(element)
        wrapper = self._controls.get(element.id)
        if wrapper is None:
            return (
                f'Could not type into "{element.label}": it is not in '
                "the latest snapshot. Take a fresh snapshot."
            )
        # Re-check on the live control, not just the snapshot.
        is_password = getattr(wrapper, "is_password", False)
        if callable(is_password):
            is_password = is_password()
        if is_password:
            raise ValueError(
                "refusing to type into a password control -- credentials "
                "are typed by you, never by the agent"
            )
        for method in ("set_text", "set_edit_text"):
            setter = getattr(wrapper, method, None)
            if callable(setter):
                setter(value)
                return f'Typed into "{element.label}".'
        iface_value = getattr(wrapper, "iface_value", None)
        if iface_value is not None:
            iface_value.SetValue(value)
            return f'Typed into "{element.label}".'
        # Last resort: focus and type, escaping pywinauto's special chars.
        wrapper.click_input()  # type: ignore[attr-defined]
        escaped = (
            value.replace("{", "{{").replace("}", "}}")
            .replace("+", "{+}").replace("^", "{^}")
            .replace("%", "{%}").replace("~", "{~}")
            .replace("(", "{(}").replace(")", "{)}")
        )
        wrapper.type_keys(escaped, with_spaces=True)  # type: ignore[attr-defined]
        return f'Typed into "{element.label}".'  # never echo the value

    def menu(self, path: str) -> str:
        parts = _menu_parts(path)
        for step in parts:
            elements = self.snapshot(self._window_title)
            found = resolve(elements, step, role="menuitem")
            if found.status not in ("exact", "fuzzy") or found.element is None:
                found = resolve(elements, step)
            if found.status == "ambiguous":
                names = ", ".join(f'"{c.label}"' for c in found.candidates)
                return f'Menu step "{step}" is ambiguous ({names}); not clicking.'
            if found.element is None:
                return f'Could not find menu item "{step}" in "{path}".'
            self.click(found.element)
            time.sleep(0.3)  # let the submenu open before the next step
        return f'Followed menu "{path}".'

    def focus_window(self, name: str) -> str:
        wrapper = self._find_window(name)
        if wrapper is None:
            return f'No open window matching "{name}".'
        try:
            if wrapper.is_minimized():
                wrapper.restore()
        except Exception:  # noqa: BLE001 - focus attempt still worthwhile
            pass
        wrapper.set_focus()
        self._window_title = wrapper.window_text().strip()
        return f'Focused "{self._window_title}".'

    def close_app(self, name: str) -> str:
        wrapper = self._find_window(name)
        if wrapper is None:
            return f'No open window matching "{name}".'
        title = wrapper.window_text().strip()
        wrapper.close()  # polite close; the app may prompt to save
        return f'Asked "{title}" to close (it may prompt to save first).'

    def shortcut(self, keys: str) -> str:
        normalised = validate_shortcut(keys)
        self._desktop()  # raises with the plain-English reason if unavailable
        from pywinauto.keyboard import send_keys

        modifiers, _, key = normalised.rpartition("+")
        prefix = (
            modifiers.replace("ctrl", "^").replace("alt", "%")
            .replace("shift", "+").replace("+", "")
            if modifiers else ""
        )
        special = {
            "esc": "{ESC}", "enter": "{ENTER}", "tab": "{TAB}",
            "space": "{SPACE}", "up": "{UP}", "down": "{DOWN}",
            "left": "{LEFT}", "right": "{RIGHT}", "home": "{HOME}",
            "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}",
            "backspace": "{BACKSPACE}", "delete": "{DELETE}",
        }
        send_keys(prefix + special.get(key, key))
        return f"Pressed {normalised}."


class MockProgramBackend(ProgramBackend):
    """In-memory program backend for tests/demos; records ``actions``.

    ``windows`` maps window title -> its elements. The first window is
    foreground until :meth:`focus_window` switches. Actions are tuples:
    ``("click", id)``, ``("set_text", id, value)``, ``("menu", path)``,
    ``("focus_window", name)``, ``("close_app", name)``,
    ``("shortcut", normalised_keys)``. Refusals (password, shortcut
    outside the allowlist) raise ``ValueError`` and are not recorded.
    """

    def __init__(self, windows: dict[str, list[Element]]) -> None:
        self._windows = {name: list(els) for name, els in windows.items()}
        self._foreground = next(iter(self._windows), "")
        self.actions: list[tuple] = []

    def health(self) -> tuple[bool, str]:
        return True, "Mock program backend (test/demo) -- no real apps connected."

    def windows(self) -> list[str]:
        return list(self._windows)

    def snapshot(self, window: str = "") -> list[Element]:
        if window:
            for name, elements in self._windows.items():
                if name.lower() == window.lower() or window.lower() in name.lower():
                    return list(elements)
            return []
        return list(self._windows.get(self._foreground, []))

    def click(self, element: Element) -> str:
        self.actions.append(("click", element.id))
        return f'Clicked "{element.label}".'

    def set_text(self, element: Element, value: str) -> str:
        _refuse_password(element)
        self.actions.append(("set_text", element.id, value))
        return f'Typed into "{element.label}".'

    def menu(self, path: str) -> str:
        _menu_parts(path)  # validate shape even in the mock
        self.actions.append(("menu", path))
        return f'Followed menu "{path}".'

    def focus_window(self, name: str) -> str:
        for title in self._windows:
            if title.lower() == name.lower() or name.lower() in title.lower():
                self._foreground = title
                self.actions.append(("focus_window", title))
                return f'Focused "{title}".'
        return f'No open window matching "{name}".'

    def close_app(self, name: str) -> str:
        for title in list(self._windows):
            if title.lower() == name.lower() or name.lower() in title.lower():
                del self._windows[title]
                if self._foreground == title:
                    self._foreground = next(iter(self._windows), "")
                self.actions.append(("close_app", title))
                return f'Asked "{title}" to close (it may prompt to save first).'
        return f'No open window matching "{name}".'

    def shortcut(self, keys: str) -> str:
        normalised = validate_shortcut(keys)
        self.actions.append(("shortcut", normalised))
        return f"Pressed {normalised}."


def make_program_backend() -> ProgramBackend | None:
    """Return the real backend when available, else ``None``.

    Availability means Windows plus pywinauto installed; callers fall
    back to screen (vision) mode on ``None`` and can show
    ``PyWinAutoBackend().health()[1]`` as the reason.
    """
    backend = PyWinAutoBackend()
    ok, _detail = backend.health()
    return backend if ok else None
