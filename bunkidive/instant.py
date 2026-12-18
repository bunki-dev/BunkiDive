"""Instant commands: zero model call for the obvious stuff.

"Scroll down", "press enter", "open SEEK", "stop" should not wait on
a vision model — Skydive's party trick is partly that trivial commands
feel instantaneous. These are pattern-matched locally from the user's
own words and dispatched through the *same* safety gate as planner
commands (user-typed text can still be blocked: ask it to type a
password and the gate refuses). Anything that needs eyes on the
screen — clicking a specific button, reading a page — falls through
to the planner.

Matched shapes (case-insensitive, polite filler ignored):
  stop | halt | cancel
  scroll [down|up] [a bit|more|N]      page down | page up
  press|hit|tap <key>                   (allowlisted keys only)
  wait [N] [seconds]
  open|go to <preset name | known site | domain>
  type "..."  /  type <words>           (gate still applies)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .grammar import ALLOWED_KEYS, Command, GrammarError, parse_line

# Sites Bhanuka actually uses; "open seek" -> this URL, no model call.
KNOWN_SITES = {
    "seek": "https://au.seek.com",
    "github": "https://github.com/bunki-dev",
    "roomsense": "https://github.com/bunki-dev/roomsense",
    "bunkidive": "https://github.com/bunki-dev/BunkiDive",
    "linkedin": "https://www.linkedin.com/in/bhanuka-samarakkody",
    "coles": "https://careers.colesgroup.com.au",
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
}

# Apps that may be launched by name (executor uses the OS opener).
KNOWN_APPS = {
    "notepad": "notepad", "calculator": "calc", "explorer": "explorer",
    "chrome": "chrome", "edge": "msedge", "firefox": "firefox",
    "vs code": "code", "vscode": "code",
    "excel": "excel", "word": "winword", "powerpoint": "powerpnt",
    "settings": "ms-settings:", "file explorer": "explorer",
    "task manager": "taskmgr", "spotify": "spotify",
}

_FILLER = re.compile(
    r"^(please\s+|can you\s+|could you\s+|hey bunkidive[,\s]+|bunkidive[,\s]+)+",
    re.IGNORECASE)
_DOMAIN = re.compile(
    r"^(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(/[^\s]*)?$", re.IGNORECASE)


@dataclass
class InstantMatch:
    steps: list          # list[PlannedStep-like (command, intent)]
    summary: str         # plain-English done line
    stop: bool = False   # user said stop/halt/cancel


def _step(cmd: Command, intent: str):
    # Local import to avoid a cycle (planner imports capture/grammar).
    from .planner import PlannedStep
    return PlannedStep(cmd, intent)


def _clean(text: str) -> str:
    t = " ".join(str(text or "").strip().split())
    t = _FILLER.sub("", t)
    return t.rstrip(".!").strip()


def match_instant(text: str, presets: dict | None = None) -> InstantMatch | None:
    """Return an InstantMatch, or None to fall through to the planner."""
    t = _clean(text)
    low = t.lower()
    if not low:
        return None

    if low in ("stop", "halt", "cancel", "stop it", "stop now"):
        return InstantMatch([], "Stopped.", stop=True)

    m = re.fullmatch(r"scroll\s*(down|up)?\s*(a bit|more|a lot|\d+)?", low)
    if m:
        direction = -1 if m.group(1) == "up" else 1
        amount = {"a bit": 240, "more": 600, "a lot": 1200}.get(
            m.group(2), None)
        if amount is None:
            amount = int(m.group(2)) if m.group(2) else 500
        dy = direction * max(40, min(2000, amount))
        cmd = Command("scroll", (dy,), f"scroll {dy}")
        return InstantMatch(
            [_step(cmd, f"scroll {'down' if dy > 0 else 'up'} (instant)")],
            f"Scrolled {'down' if dy > 0 else 'up'}.")

    m = re.fullmatch(r"page\s*(down|up)", low)
    if m:
        key = "pagedown" if m.group(1) == "down" else "pageup"
        return InstantMatch(
            [_step(Command("press", (key,), f"press {key}"),
                   f"page {m.group(1)} (instant)")],
            f"Paged {m.group(1)}.")

    m = re.fullmatch(r"(?:press|hit|tap)\s+([a-z]+)", low)
    if m and m.group(1) in ALLOWED_KEYS:
        key = m.group(1)
        return InstantMatch(
            [_step(Command("press", (key,), f"press {key}"),
                   f"press {key} (instant)")],
            f"Pressed {key}.")

    m = re.fullmatch(r"wait\s*(\d+(?:\.\d+)?)?\s*(?:seconds?|s)?", low)
    if m and low.startswith("wait"):
        secs = min(30.0, float(m.group(1))) if m.group(1) else 2.0
        return InstantMatch(
            [_step(Command("wait", (secs,), f"wait {secs}"),
                   "wait (instant)")],
            f"Waited {secs:g} seconds.")

    if low in ("new tab", "open new tab", "open a new tab"):
        return InstantMatch(
            [_step(Command("tab_new", (), "tab_new"), "new tab (instant)")],
            "Opened a new tab.")
    if low in ("close tab", "close this tab", "close the tab"):
        return InstantMatch(
            [_step(Command("tab_close", (), "tab_close"),
                   "close tab (instant)")],
            "Closed the tab.")
    if low in ("back", "go back", "previous page"):
        return InstantMatch(
            [_step(Command("tab_back", (), "tab_back"), "go back (instant)")],
            "Went back.")

    m = re.match(r"(?:search for|search|google)\s+(.+)$", low)
    if m and len(m.group(1)) >= 2:
        from urllib.parse import quote_plus
        query = m.group(1).strip()
        url = "https://www.google.com/search?q=" + quote_plus(query)
        return InstantMatch(
            [_step(Command("goto", (url,), f'goto "{url}"'),
                   f"search for {query} (instant)")],
            f"Searched for {query}.")

    m = re.match(r'(?:go to|open)\s+((?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?)$', low)
    if m:
        url = "https://" + m.group(1)
        return InstantMatch(
            [_step(Command("goto", (url,), f'goto "{url}"'),
                   f"go to {m.group(1)} (instant)")],
            f"Went to {m.group(1)}.")

    m = re.match(r"(?:open|go to|launch)\s+(.+)$", low)
    if m:
        target = m.group(1).strip()
        # Preset by name -> instant only when the preset is a pure
        # "open X" task is unsafe to assume; presets go to the planner.
        # Known site / app / bare domain are unambiguous.
        if target in KNOWN_SITES:
            url = KNOWN_SITES[target]
            return InstantMatch(
                [_step(Command("open", (url,), f"open {url}"),
                       f"open {target} (instant)")],
                f"Opened {target}.")
        if target in KNOWN_APPS:
            app = KNOWN_APPS[target]
            return InstantMatch(
                [_step(Command("open", (app,), f"open {app}"),
                       f"open {target} (instant)")],
                f"Opened {target}.")
        dm = _DOMAIN.match(target)
        if dm and " " not in target:
            url = target if target.startswith("http") else "https://" + target
            return InstantMatch(
                [_step(Command("open", (url,), f"open {url}"),
                       f"open {dm.group(1)} (instant)")],
                f"Opened {dm.group(1)}.")
        return None

    m = re.match(r'type\s+"([^"]+)"$', t) or re.match(r"type\s+(.+)$", t)
    if m:
        typed = m.group(1).strip()
        # Route through the grammar so shell-pattern typing is rejected
        # exactly as planner typing is; the gate then classifies it.
        try:
            cmd = parse_line(f'type "{typed}"')
        except GrammarError:
            cmd = Command("type", (typed,), f'type "{typed}"')
        intent = "type the text you dictated (instant)"
        if re.search(r"(?i)\b(password|passcode|otp|pin code)\b", typed):
            intent = "type into the password field (instant)"
        return InstantMatch([_step(cmd, intent)], "Typed that.")

    return None
