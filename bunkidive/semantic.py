"""Semantic (DOM / UI-Automation) element model shared by all backends.

Vision is the fallback in BunkiDive; when a page or a native app can tell
us its own structure, that is faster and far more reliable than reading
pixels. This module is the common vocabulary for that mode:

* :class:`Element` -- one interactive (or static) thing on a page/window,
  with coordinates normalised to 0-1000 on both axes, exactly like the
  vision grammar, so the planner and safety gate see one coordinate space.
* :func:`resolve` -- turn a planner phrase like ``"Apply"`` or
  ``"the search box"`` into a single element, or honestly report that the
  match is ambiguous / missing instead of guessing.
* :func:`compact_context` -- render elements as a few short lines for the
  planner prompt. Password values are never included.
* :func:`detect_mode` -- pick ``"screen"`` / ``"browser"`` / ``"program"``
  for a task, falling back to screen when a backend is unavailable.

Stdlib only, no I/O. Backends live in :mod:`bunkidive.browser` (DOM via
Chrome DevTools Protocol) and :mod:`bunkidive.program` (Windows UI
Automation); both produce :class:`Element` lists and consume resolutions.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

__all__ = [
    "Element",
    "Resolution",
    "resolve",
    "compact_context",
    "detect_mode",
    "normalise",
    "canonical_role",
    "INTERACTIVE_ROLES",
]

MODES = ("screen", "browser", "program")

# Roles a user can act on. These outrank static text when scores tie, so
# "Apply" resolves to the Apply *button*, not the heading that mentions it.
INTERACTIVE_ROLES = frozenset({
    "button", "link", "textbox", "searchbox", "checkbox", "radio",
    "combobox", "menuitem", "tab", "switch", "slider", "listitem",
    "cell", "treeitem",
})

# Planner/UIA/DOM role spellings -> the canonical role used on Element.
_ROLE_ALIASES = {
    "button": "button",
    "pushbutton": "button",
    "link": "link",
    "hyperlink": "link",
    "textbox": "textbox",
    "text box": "textbox",
    "input": "textbox",
    "field": "textbox",
    "text field": "textbox",
    "edit": "textbox",
    "searchbox": "searchbox",
    "search box": "searchbox",
    "checkbox": "checkbox",
    "check box": "checkbox",
    "radio": "radio",
    "radiobutton": "radio",
    "radio button": "radio",
    "combobox": "combobox",
    "combo box": "combobox",
    "dropdown": "combobox",
    "drop down": "combobox",
    "select": "combobox",
    "menuitem": "menuitem",
    "menu item": "menuitem",
    "menu": "menuitem",
    "tab": "tab",
    "tabitem": "tab",
    "tab item": "tab",
    "switch": "switch",
    "toggle": "switch",
    "slider": "slider",
    "listitem": "listitem",
    "list item": "listitem",
    "treeitem": "treeitem",
    "tree item": "treeitem",
    "cell": "cell",
    "dataitem": "cell",
    "data item": "cell",
    "text": "text",
    "static": "text",
    "label": "text",
    "heading": "heading",
    "header": "heading",
    "image": "image",
    "img": "image",
    "window": "window",
    "pane": "pane",
    "document": "document",
}

# A role filter matches any of these canonical roles. "textbox" should
# also find a search box; "input"/"field" should find anything typeable.
_ROLE_FILTERS = {
    "textbox": frozenset({"textbox", "searchbox"}),
    "searchbox": frozenset({"searchbox", "textbox"}),
    "combobox": frozenset({"combobox"}),
}


def canonical_role(role: str) -> str:
    """Map a role spelling (``"Edit"``, ``"menu item"``) to canonical form."""
    key = re.sub(r"\s+", " ", (role or "").strip().lower())
    return _ROLE_ALIASES.get(key, key.replace(" ", ""))


def _clamp1000(value: object) -> int:
    try:
        number = int(round(float(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return max(0, min(1000, number))


@dataclass(frozen=True)
class Element:
    """One element from a browser DOM or a native window's control tree.

    ``rect`` is ``(x1, y1, x2, y2)`` normalised to 0-1000. ``attrs`` holds
    backend detail such as ``{"tag": "input", "type": "password"}`` or
    ``{"window": "Excel", "is_password": True}``. Password *values* must
    never be stored in ``attrs`` by a backend; if one somehow is,
    :func:`compact_context` redacts it before it can reach a prompt.
    """

    id: str
    kind: str  # "browser" | "program"
    role: str
    name: str
    text: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    attrs: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        rect = tuple(self.rect) if self.rect else (0, 0, 0, 0)
        rect = (rect + (0, 0, 0, 0))[:4]
        object.__setattr__(self, "rect", tuple(_clamp1000(v) for v in rect))
        object.__setattr__(self, "role", canonical_role(self.role))
        object.__setattr__(self, "attrs", dict(self.attrs or {}))

    @property
    def centre(self) -> tuple[int, int]:
        """Centre of the element in normalised 0-1000 coordinates."""
        x1, y1, x2, y2 = self.rect
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    @property
    def label(self) -> str:
        """Best human-readable label: accessible name, else visible text."""
        return (self.name or self.text or "").strip()

    @property
    def is_interactive(self) -> bool:
        return self.role in INTERACTIVE_ROLES

    @property
    def is_visible(self) -> bool:
        if self.attrs.get("visible") is False or self.attrs.get("hidden"):
            return False
        x1, y1, x2, y2 = self.rect
        return x2 > x1 and y2 > y1

    @property
    def is_password(self) -> bool:
        return bool(
            self.attrs.get("is_password")
            or str(self.attrs.get("type", "")).lower() == "password"
        )


@dataclass(frozen=True)
class Resolution:
    """Outcome of :func:`resolve`.

    ``status`` is ``"exact"``, ``"fuzzy"``, ``"ambiguous"`` or ``"none"``.
    ``element`` is set only for exact/fuzzy; ``candidates`` holds the tied
    elements for ambiguous, the winner for exact/fuzzy, and is empty for
    none -- so a caller can ask the user instead of clicking a guess.
    """

    status: str
    element: Element | None = None
    candidates: tuple[Element, ...] = ()


_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Lowercase, drop punctuation, collapse whitespace. For matching only."""
    return _SPACE.sub(" ", _PUNCT.sub(" ", (text or "").lower())).strip()


def _rank(element: Element) -> int:
    """Tie-break rank: visible interactive > visible other > static > hidden."""
    if not element.is_visible:
        return -1
    if element.is_interactive:
        return 2
    if element.role in ("text", "heading", "image", "pane"):
        return 0
    return 1


def _score(query: str, candidate: str) -> float:
    """Match score for one normalised label; 0 means no match.

    Tiers: exact 100, startswith 90, substring 80, fuzzy < 80. Within a
    tier every match scores the same on purpose -- "Apply now" and
    "Apply later" for the query "apply" are equally good, so the caller
    hears "ambiguous" rather than a coin flip.
    """
    if not query or not candidate:
        return 0.0
    if candidate == query:
        return 100.0
    if candidate.startswith(query):
        return 90.0
    if query in candidate:
        return 80.0
    ratio = difflib.SequenceMatcher(None, query, candidate).ratio()
    query_tokens = set(query.split())
    cand_tokens = set(candidate.split())
    if query_tokens and cand_tokens:
        overlap = len(query_tokens & cand_tokens) / len(query_tokens)
        # Word order differs but every query word is present ("now apply"
        # for "apply now"): treat as a strong fuzzy match.
        if overlap == 1.0:
            ratio = max(ratio, 0.9)
        elif overlap >= 0.5:
            ratio = max(ratio, overlap * 0.85)
    if ratio >= 0.72:
        # Keep fuzzy strictly below the substring tier.
        return 70.0 + (ratio - 0.72) * 30.0
    return 0.0


def resolve(
    elements: list[Element] | tuple[Element, ...],
    query: str,
    role: str | None = None,
) -> Resolution:
    """Resolve a planner phrase to one element.

    Matching is case/punctuation-insensitive over each element's name and
    text: exact first, then startswith, then substring, then token-overlap
    / difflib fuzzy (ratio >= 0.72). ``role`` (aliases like ``"field"``,
    ``"input"``, ``"menu item"`` accepted) restricts the search to that
    role. Equally-good matches return ``"ambiguous"`` with all tied
    candidates, except that a visible interactive element beats static
    text at the same score. No match returns ``"none"``.
    """
    wanted = normalise(query)
    if not wanted:
        return Resolution("none")

    pool = list(elements)
    if role:
        canonical = canonical_role(role)
        allowed = _ROLE_FILTERS.get(canonical, frozenset({canonical}))
        pool = [el for el in pool if el.role in allowed]
        if not pool:
            return Resolution("none")

    scored: list[tuple[float, int, Element]] = []
    for element in pool:
        best = max(
            _score(wanted, normalise(element.name)),
            _score(wanted, normalise(element.text)),
        )
        if best > 0:
            scored.append((round(best, 3), _rank(element), element))

    if not scored:
        return Resolution("none")

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    top_score, top_rank, top = scored[0]
    tied = tuple(
        el for score, rank, el in scored
        if score == top_score and rank == top_rank
    )
    if len(tied) > 1:
        return Resolution("ambiguous", None, tied)
    status = "exact" if top_score >= 100.0 else "fuzzy"
    return Resolution(status, top, (top,))


def _clean(text: str, limit: int) -> str:
    cleaned = _SPACE.sub(" ", str(text or "")).strip().replace('"', "'")
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def compact_context(
    elements: list[Element] | tuple[Element, ...],
    mode: str,
    cap: int = 40,
    max_chars: int = 2400,
) -> str:
    """Render elements as compact planner-prompt lines.

    Example::

        Mode: browser (semantic DOM, coordinates normalised 0-1000)
        [browser] button "Apply" @812,640
        [browser] textbox "Email" @500,420 value="a@example.com"
        [browser] textbox "Password" @500,480 value="[redacted]"

    Interactive elements come first (original order preserved within each
    group), then static ones, until ``cap`` elements or ``max_chars``
    characters run out. A password field's value is always redacted --
    and backends should not have read it in the first place.
    """
    header = f"Mode: {mode} (semantic, coordinates normalised 0-1000)"
    if max_chars <= len(header):
        return header[:max_chars]

    ordered = sorted(elements, key=lambda el: 0 if el.is_interactive else 1)
    lines = [header]
    total = len(header)
    shown = 0
    for element in ordered:
        if shown >= cap:
            break
        x, y = element.centre
        line = f'[{element.kind}] {element.role} "{_clean(element.label, 80)}" @{x},{y}'
        if "value" in element.attrs and element.attrs["value"] not in (None, ""):
            if element.is_password:
                line += ' value="[redacted]"'
            else:
                line += f' value="{_clean(str(element.attrs["value"]), 40)}"'
        elif element.is_password:
            line += ' value="[redacted]"'
        if total + 1 + len(line) > max_chars:
            break
        lines.append(line)
        total += 1 + len(line)
        shown += 1

    if shown == 0 and elements:
        # Even one line did not fit; say so rather than looking empty.
        note = "(elements found but none fit the context budget)"
        if total + 1 + len(note) <= max_chars:
            lines.append(note)
    elif not elements:
        lines.append("(no elements found)")
    elif shown < len(elements):
        note = f"(+{len(elements) - shown} more elements not shown)"
        if total + 1 + len(note) <= max_chars:
            lines.append(note)
    return "\n".join(lines)


# Strong signals name a specific place; generic ones only hint. Weights let
# "search SEEK for jobs" beat the generic program word "file" in the same
# sentence, and vice versa for "search the Excel file".
_BROWSER_STRONG = (
    "browser", "website", "web site", "webpage", "web page", "url",
    "seek", "github", "linkedin", "google", "chrome", "online",
    "http://", "https://", "www.",
)
_BROWSER_WEAK = ("web", "site", "search", "tab", "link", "page")
_PROGRAM_STRONG = (
    "excel", "explorer", "settings", "notepad", "powerpoint",
    "outlook", "spreadsheet", "file explorer", "control panel",
    "calculator", "word document", "microsoft word",
)
_PROGRAM_WEAK = (
    "app", "application", "window", "file", "folder", "document",
    "desktop", "program",
)
_URL_RE = re.compile(r"\b[\w-]+(\.[\w-]+)+(/\S*)?\b")


def _signal_score(task_lower: str, strong: tuple, weak: tuple) -> int:
    score = 0
    for word in strong:
        if re.search(r"(?<![\w])" + re.escape(word) + r"(?![\w])", task_lower):
            score += 2
    for word in weak:
        if re.search(r"\b" + re.escape(word) + r"\b", task_lower):
            score += 1
    return score


def detect_mode(
    task: str,
    *,
    browser_available: bool = False,
    program_available: bool = False,
    override: str = "auto",
) -> str:
    """Pick ``"screen"``, ``"browser"`` or ``"program"`` for a task.

    A non-``"auto"`` override always wins. Otherwise web/site/URL/search
    and named sites (SEEK, GitHub, LinkedIn) point at the browser, while
    Excel/Word/Explorer/Settings/app/window/file point at native program
    mode. If the preferred backend is unavailable the answer is
    ``"screen"`` (vision fallback), never the other semantic backend --
    a DOM snapshot of the wrong place helps nobody.
    """
    if override != "auto":
        if override not in MODES:
            raise ValueError(
                f"override must be 'auto' or one of {MODES}, got {override!r}"
            )
        return override

    text = task or ""
    lower = text.lower()
    browser_score = _signal_score(lower, _BROWSER_STRONG, _BROWSER_WEAK)
    program_score = _signal_score(lower, _PROGRAM_STRONG, _PROGRAM_WEAK)
    if _URL_RE.search(lower) and any(
        tld in lower for tld in (".com", ".au", ".org", ".net", ".io", ".co")
    ):
        browser_score += 2
    # Capitalised "Word" is the app; lowercase "word" is just a word.
    if re.search(r"\bWord\b", text):
        program_score += 2

    if browser_score == 0 and program_score == 0:
        return "screen"
    if browser_score >= program_score:
        return "browser" if browser_available else "screen"
    return "program" if program_available else "screen"
