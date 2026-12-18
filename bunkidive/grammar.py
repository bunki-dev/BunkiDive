"""Strict command grammar for the planner.

The planner model may only ever emit commands from this grammar, one per
line. Anything else is rejected before it can reach the safety gate or the
executor. Coordinates are normalised to 0-1000 on both axes so the model
never needs to know the real screen resolution.

Grammar:
    click x y
    type "text"
    press key
    scroll dy
    drag x1 y1 x2 y2
    wait seconds
    done "summary"
    ask "question"
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

COORD_MIN, COORD_MAX = 0, 1000
MAX_TYPE_LEN = 500
MAX_WAIT_S = 30.0
MAX_SCROLL = 2000

# Keys the planner is allowed to press. Deliberately no modifier combos,
# no function-key macros, nothing that opens a shell or run dialog.
ALLOWED_KEYS = frozenset({
    "enter", "tab", "esc", "space", "backspace", "delete",
    "up", "down", "left", "right", "home", "end",
    "pageup", "pagedown",
})

# Text that must never be typed, regardless of what the planner asks.
# (The safety gate has its own, wider checks; this is defence in depth.)
_FORBIDDEN_TYPE = re.compile(
    r"(?i)(powershell|cmd\.exe|bash\s+-c|rm\s+-rf|format\s+[a-z]:|"
    r"curl\s+.*\|\s*(sh|bash)|Invoke-Expression|iex\s*\()"
)


class GrammarError(ValueError):
    """Raised when a planner line is outside the grammar."""


@dataclass(frozen=True)
class Command:
    verb: str
    args: tuple = ()
    raw: str = ""

    def __str__(self) -> str:  # canonical rendering for logs/UI
        if self.verb in ("type", "done", "ask"):
            return f'{self.verb} "{self.args[0]}"'
        return " ".join([self.verb, *(str(a) for a in self.args)])


def _coord(token: str) -> int:
    try:
        value = int(token)
    except ValueError:
        raise GrammarError(f"coordinate not an integer: {token!r}")
    if not COORD_MIN <= value <= COORD_MAX:
        raise GrammarError(f"coordinate out of range 0-1000: {value}")
    return value


def _quoted(rest: str, verb: str) -> str:
    rest = rest.strip()
    if len(rest) < 2 or not (rest.startswith('"') and rest.endswith('"')):
        raise GrammarError(f'{verb} requires a double-quoted string')
    try:
        parts = shlex.split(rest)
    except ValueError as exc:
        raise GrammarError(f"unparseable quoted string: {exc}")
    if len(parts) != 1:
        raise GrammarError(f"{verb} takes exactly one quoted string")
    return parts[0]


def parse_line(line: str) -> Command:
    """Parse one planner line into a Command, or raise GrammarError."""
    raw = line.strip()
    if not raw:
        raise GrammarError("empty line")
    if "\n" in raw or "\r" in raw:
        raise GrammarError("multiple lines in one command")
    verb, _, rest = raw.partition(" ")
    verb = verb.lower()
    rest = rest.strip()

    if verb == "click":
        parts = rest.split()
        if len(parts) != 2:
            raise GrammarError("click takes x y")
        return Command("click", (_coord(parts[0]), _coord(parts[1])), raw)

    if verb == "drag":
        parts = rest.split()
        if len(parts) != 4:
            raise GrammarError("drag takes x1 y1 x2 y2")
        return Command("drag", tuple(_coord(p) for p in parts), raw)

    if verb == "scroll":
        parts = rest.split()
        if len(parts) != 1:
            raise GrammarError("scroll takes one dy value")
        try:
            dy = int(parts[0])
        except ValueError:
            raise GrammarError(f"scroll dy not an integer: {parts[0]!r}")
        if dy == 0 or abs(dy) > MAX_SCROLL:
            raise GrammarError(f"scroll dy out of range: {dy}")
        return Command("scroll", (dy,), raw)

    if verb == "press":
        key = rest.lower()
        if key not in ALLOWED_KEYS:
            raise GrammarError(f"key not allowed: {rest!r}")
        return Command("press", (key,), raw)

    if verb == "wait":
        try:
            seconds = float(rest)
        except ValueError:
            raise GrammarError(f"wait seconds not a number: {rest!r}")
        if not 0 < seconds <= MAX_WAIT_S:
            raise GrammarError(f"wait out of range: {seconds}")
        return Command("wait", (seconds,), raw)

    if verb in ("type", "done", "ask"):
        text = _quoted(rest, verb)
        if verb == "type":
            if not text:
                raise GrammarError("type text is empty")
            if len(text) > MAX_TYPE_LEN:
                raise GrammarError("type text too long")
            if _FORBIDDEN_TYPE.search(text):
                raise GrammarError("type text matches forbidden pattern")
        return Command(verb, (text,), raw)

    raise GrammarError(f"unknown verb: {verb!r}")


def parse_plan(text: str) -> tuple[list[Command], list[str]]:
    """Parse a multi-line planner reply.

    Returns (commands, rejected_lines). Blank lines and lines starting
    with '#' are ignored. Rejected lines are reported, never executed.
    """
    commands: list[Command] = []
    rejected: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Models love wrapping output in code fences; strip them.
        if stripped.startswith("```"):
            continue
        try:
            commands.append(parse_line(stripped))
        except GrammarError:
            rejected.append(stripped)
    return commands, rejected
