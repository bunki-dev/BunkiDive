"""Plain-English narration for the conversation interface.

The conversation IS the interface: what the user says and what the
agent says/does must be big, clear and impossible to miss. Every
planner command therefore gets a spoken-style line — "Opening your
saved jobs…", "I need your OK before I click Send." — generated
deterministically from the command, the planner's declared intent and
the safety gate's verdict. No extra model call: templates only, so
narration can never invent facts the gate didn't decide.
"""
from __future__ import annotations

import re

from .grammar import Command

# Intent fragments worth turning into a gerund phrase as-is.
_STRIP_PREFIX = re.compile(
    r"^(please\s+)?(click|tap|press|type|enter|open|go to|navigate to|"
    r"scroll|drag|wait|look at|check|find)\s+",
    re.IGNORECASE,
)


def _target_phrase(intent: str) -> str:
    """'click the Send application button' -> 'the Send application button'."""
    text = (intent or "").strip().rstrip(".")
    return _STRIP_PREFIX.sub("", text)


def _short(text: str, limit: int = 90) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def confirm_question(cmd: Command, intent: str, reason: str) -> str:
    """The big inline question on a CONFIRM card."""
    target = _target_phrase(intent)
    if cmd.verb == "click":
        what = f"click {target}" if target else "click there"
    elif cmd.verb == "drag":
        what = f"drag {target}" if target else "drag that"
    elif cmd.verb == "press" and cmd.args[0] == "enter":
        what = "press Enter and submit that"
    elif cmd.verb == "type":
        what = f"type into {target}" if target else "type that in"
    elif cmd.verb == "open":
        what = f"open {target}" if target else "open that"
    elif cmd.verb in ("click_text", "click_control"):
        what = f'click "{cmd.args[0]}"'
    elif cmd.verb in ("fill_label", "set_text"):
        what = f'fill in the {cmd.args[0]} field'
    elif cmd.verb == "close_app":
        what = f"close {cmd.args[0]} (unsaved work could be lost)"
    elif cmd.verb == "menu":
        what = f'open the {cmd.args[0]} menu'
    elif cmd.verb == "goto":
        what = f"go to {cmd.args[0]}"
    elif cmd.verb == "press":
        what = f"press {cmd.args[0]}"
    else:
        what = f"do that ({cmd.verb})"
    return f"Can I {what}?"


def blocked_line(cmd: Command, intent: str, reason: str) -> str:
    """Clear red-bubble line for a BLOCKED command. Never echoes secrets."""
    r = (reason or "").lower()
    if "credential" in r or "password" in r:
        return "I won't type passwords — that's blocked. Sign in yourself, then tell me to continue."
    if "card" in r:
        return "I won't type card numbers — that's blocked."
    if "shell" in r:
        return "I won't type shell commands — that's blocked."
    if "exfiltrat" in r:
        return "That looks like sending credentials somewhere — blocked."
    return f"I can't do that — blocked ({_short(reason, 70)})."


def narrate(cmd: Command | None, intent: str = "", verdict: str = "safe",
            reason: str = "", state: str = "executed",
            outcome: str = "", guide: bool = False) -> str:
    """One spoken-style line for a command event.

    verdict: safe|confirm|blocked|rejected|done|ask
    state:   pending|executed|declined|blocked|rejected|done|asked
    """
    if verdict == "rejected" or cmd is None:
        return "The planner suggested something outside my command grammar, so I ignored it."
    if verdict == "done" or cmd.verb == "done":
        summary = _short(cmd.args[0], 220)
        return summary if summary.endswith((".", "!", "?")) else summary + "."
    if verdict == "ask" or cmd.verb == "ask":
        return _short(cmd.args[0], 220)
    if verdict == "blocked" or state == "blocked":
        return blocked_line(cmd, intent, reason)
    if verdict == "confirm":
        if state == "pending":
            return "I need your OK first. " + confirm_question(cmd, intent, reason)
        if state == "declined":
            return "OK, I won't do that. Tell me what you'd like instead."
        # approved + executed falls through to the action line below

    target = _target_phrase(intent)
    prefix = "Pointing at" if guide else None
    if cmd.verb == "click":
        if guide:
            return f"Pointing at {target} — guide mode, so I'm not clicking." \
                if target else "Pointing there — guide mode, so I'm not clicking."
        return f"Clicking {target}…" if target else "Clicking there…"
    if cmd.verb == "drag":
        if guide:
            return "Showing you the drag — guide mode, so I'm not moving anything."
        return f"Dragging {target}…" if target else "Dragging that…"
    if cmd.verb == "type":
        # Never narrate typed text verbatim at length; a short echo is
        # what the user would see on their own screen anyway.
        shown = _short(cmd.args[0], 48)
        if guide:
            return f'I would type "{shown}" here — guide mode, so I\'m not typing.'
        return f'Typing "{shown}"…'
    if cmd.verb == "press":
        key = cmd.args[0]
        if key == "enter":
            return "Pressing Enter…" if not guide else \
                "I'd press Enter here — guide mode, so I'm not pressing it."
        return f"Pressing {key}…"
    if cmd.verb == "open":
        what = target or str(cmd.args[0])
        if guide:
            return f"I would open {what} — guide mode, so I'm not opening it."
        return f"Opening {what}…"
    if cmd.verb in ("click_text", "click_control"):
        if guide:
            return f'Pointing at "{cmd.args[0]}" — guide mode, so I\'m not clicking.'
        return f'Clicking "{cmd.args[0]}"…'
    if cmd.verb in ("fill_label", "set_text"):
        shown = _short(cmd.args[1], 40)
        if guide:
            return f'I would fill {cmd.args[0]} with "{shown}" — guide mode.'
        return f'Filling {cmd.args[0]} with "{shown}"…'
    if cmd.verb == "goto":
        return f"Going to {cmd.args[0]}…"
    if cmd.verb == "extract_text":
        return "Reading the page text…"
    if cmd.verb == "tab_new":
        return "Opening a new tab…"
    if cmd.verb == "tab_close":
        return "Closing this tab…"
    if cmd.verb == "tab_back":
        return "Going back…"
    if cmd.verb == "menu":
        return f"Opening the {cmd.args[0]} menu…"
    if cmd.verb == "focus_window":
        return f"Bringing {cmd.args[0]} to the front…"
    if cmd.verb == "close_app":
        return f"Closing {cmd.args[0]}…"
    if cmd.verb == "shortcut":
        return f"Pressing {cmd.args[0]}…"
    if cmd.verb == "scroll":
        direction = "down" if cmd.args[0] > 0 else "up"
        return f"Scrolling {direction} to see more…"
    if cmd.verb == "wait":
        return "Waiting for the page to settle…"
    return f"{prefix or 'Doing'}: {cmd.verb}…"
