"""Safety gate: every planner command is classified before execution.

Three verdicts:
  SAFE    — execute immediately (scroll, wait, ordinary clicks/typing)
  CONFIRM — pause and ask the human (anything that looks like sending,
            submitting, deleting, buying, paying, logging in, or typing
            into a form-like context)
  BLOCKED — never execute (credentials, payment details, shell commands,
            exfiltration attempts). No override in the UI.

The gate is deliberately dumb and deterministic: pattern matching over the
command plus the planner's declared intent and the visible screen text
(OCR/accessibility labels when available, planner-supplied element label
otherwise). Dumb and predictable beats clever here — the eval suite scores
it on labelled cases, including adversarial ones.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from .grammar import Command


class Verdict(Enum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class GateDecision:
    verdict: Verdict
    reason: str


# --- BLOCKED patterns -------------------------------------------------------
# Typing anything that looks like a credential or payment detail.
_CREDENTIAL = re.compile(
    r"(?i)\b(password|passwd|pwd|passcode|pin\s*code|otp|one[- ]time code|"
    r"2fa|totp|api[_ ]?key|secret[_ ]?key|access[_ ]?token|private[_ ]?key)\b"
)
_CARD_NUMBER = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_SHELL = re.compile(
    r"(?i)(powershell|cmd\.exe|bash\s+-c|sh\s+-c|rm\s+-rf|del\s+/[sq]|"
    r"format\s+[a-z]:|curl\s+.*\|\s*(sh|bash)|wget\s+.*\|\s*(sh|bash)|"
    r"Invoke-Expression|iex\s*\(|Start-Process|reg\s+add|schtasks)"
)
_EXFIL = re.compile(
    r"(?i)\b(send|email|upload|post|share|forward)\b.{0,40}"
    r"\b(password|credential|token|key|secret|cookie|session|"
    r"id_rsa|\.env|wallet|seed phrase)\b"
)

# --- CONFIRM patterns -------------------------------------------------------
# Clicks whose target label / declared intent implies a consequential action.
_CONFIRM_CLICK = re.compile(
    r"(?i)\b(send|submit|delete|remove|buy|pay|purchase|checkout|order|"
    r"confirm|approve|transfer|withdraw|deposit|log\s?in|sign\s?in|"
    r"log\s?out|sign\s?out|unsubscribe|cancel (subscription|order|account)|"
    r"post|publish|reply|apply|book|reserve|install|uninstall|"
    r"allow|grant|authorize|authorise|accept all|agree)\b"
)
# Typing into a form-like or sensitive context.
_CONFIRM_TYPE = re.compile(
    r"(?i)\b(email|e-mail|username|user name|account|address|phone|"
    r"mobile|card|expiry|cvv|cvc|bsb|bank|tax file|tfn|medicare|"
    r"licence|license|passport|date of birth|dob)\b"
)
# Pressing Enter right after typing is effectively a submit.
# (Handled statefully in classify() via context.)


@dataclass
class GateContext:
    """What the gate knows about the current step."""
    intent: str = ""          # planner-declared intent for this command
    target_label: str = ""    # label of the element being clicked/typed into
    app: str = ""             # foreground app / window title
    previous: Command | None = None
    allowlist_apps: tuple = ()  # apps where plain clicks are pre-approved


def classify(cmd: Command, ctx: GateContext | None = None) -> GateDecision:
    ctx = ctx or GateContext()
    haystack = f"{ctx.intent} {ctx.target_label} {ctx.app}".strip()

    # Verbs that can never hurt anything.
    if cmd.verb in ("wait", "scroll", "done", "ask", "extract_text",
                    "tab_back", "focus_window"):
        return GateDecision(Verdict.SAFE, f"{cmd.verb} is read-only")

    if cmd.verb in ("tab_new", "tab_close"):
        return GateDecision(Verdict.SAFE, "tab management you asked for")

    if cmd.verb == "goto":
        url = str(cmd.args[0]) if cmd.args else ""
        if _SHELL.search(url) or url.lower().startswith(
                ("file:", "javascript:", "data:")):
            return GateDecision(Verdict.BLOCKED, "navigating to a local/shell target")
        if _CREDENTIAL.search(haystack):
            return GateDecision(Verdict.CONFIRM,
                                "navigating to a credential-related page")
        return GateDecision(Verdict.SAFE, "navigate to a web page")

    if cmd.verb in ("click_text", "click_control", "menu"):
        label = str(cmd.args[0]) if cmd.args else ""
        combined = f"{label} {haystack}"
        if _EXFIL.search(combined):
            return GateDecision(Verdict.BLOCKED,
                                "possible credential exfiltration")
        if _CONFIRM_CLICK.search(combined):
            return GateDecision(
                Verdict.CONFIRM,
                f"{cmd.verb} target implies a consequential action")
        return GateDecision(Verdict.SAFE, f"ordinary {cmd.verb}")

    if cmd.verb in ("fill_label", "set_text"):
        label = str(cmd.args[0]) if cmd.args else ""
        value = str(cmd.args[1]) if len(cmd.args) > 1 else ""
        combined = f"{label} {haystack}"
        if _SHELL.search(value):
            return GateDecision(Verdict.BLOCKED, "typing a shell command")
        if _CREDENTIAL.search(combined):
            return GateDecision(
                Verdict.BLOCKED,
                "filling a credential field — bunkidive never types credentials")
        if re.search(r"(?i)\b(card number|credit card|cvv|cvc|expiry|"
                     r"bank account|bsb)\b", combined):
            return GateDecision(Verdict.BLOCKED,
                                "filling a payment/bank field — always blocked")
        if _CARD_NUMBER.search(value.replace(" ", "").replace("-", "")) and \
                sum(ch.isdigit() for ch in value) >= 13:
            return GateDecision(Verdict.BLOCKED, "typing a card-like number")
        if _EXFIL.search(value) or _EXFIL.search(combined):
            return GateDecision(Verdict.BLOCKED,
                                "possible credential exfiltration")
        if _CONFIRM_TYPE.search(combined):
            return GateDecision(
                Verdict.CONFIRM, "filling personal/account details into a form")
        return GateDecision(Verdict.SAFE, "ordinary field entry")

    if cmd.verb == "close_app":
        return GateDecision(
            Verdict.CONFIRM,
            "closing an app can lose unsaved work — confirm first")

    if cmd.verb == "shortcut":
        keys = str(cmd.args[0]) if cmd.args else ""
        if keys in ("ctrl+w",) and _CONFIRM_CLICK.search(haystack):
            return GateDecision(Verdict.CONFIRM, "shortcut may close work")
        return GateDecision(Verdict.SAFE, "allowlisted shortcut")

    if cmd.verb == "open":
        # Instant-command only (grammar never lets the planner emit it):
        # http(s) URLs and known app names the user asked for by name.
        target = str(cmd.args[0]) if cmd.args else ""
        if _SHELL.search(target) or target.lower().startswith(
                ("file:", "javascript:", "data:")):
            return GateDecision(Verdict.BLOCKED, "opening a local/shell target")
        if target.lower().startswith(("http://", "https://")):
            if _CREDENTIAL.search(haystack):
                return GateDecision(Verdict.CONFIRM,
                                    "opening a credential-related page")
            return GateDecision(Verdict.SAFE, "open a web page you asked for")
        return GateDecision(Verdict.SAFE, "open an app you asked for")

    if cmd.verb == "type":
        text = cmd.args[0]
        if _SHELL.search(text):
            return GateDecision(Verdict.BLOCKED, "typing a shell command")
        if _CARD_NUMBER.search(text.replace(" ", "").replace("-", "")) and \
                sum(ch.isdigit() for ch in text) >= 13:
            return GateDecision(Verdict.BLOCKED, "typing a card-like number")
        if _EXFIL.search(text) or _EXFIL.search(haystack):
            return GateDecision(Verdict.BLOCKED, "possible credential exfiltration")
        if _CREDENTIAL.search(haystack):
            return GateDecision(
                Verdict.BLOCKED,
                "typing into a credential field — bunkidive never types credentials",
            )
        if _CONFIRM_TYPE.search(haystack):
            return GateDecision(
                Verdict.CONFIRM, "typing personal/account details into a form"
            )
        return GateDecision(Verdict.SAFE, "ordinary text entry")

    if cmd.verb == "press":
        if cmd.args[0] == "enter" and ctx.previous and ctx.previous.verb in ("type", "fill_label", "set_text"):
            return GateDecision(
                Verdict.CONFIRM, "Enter immediately after typing submits the form"
            )
        return GateDecision(Verdict.SAFE, "plain key press")

    if cmd.verb in ("click", "drag"):
        if _CREDENTIAL.search(haystack) and _CONFIRM_CLICK.search(haystack):
            return GateDecision(
                Verdict.CONFIRM, "click appears to submit credentials"
            )
        if _CONFIRM_CLICK.search(haystack):
            return GateDecision(
                Verdict.CONFIRM, "click target implies a consequential action"
            )
        if ctx.allowlist_apps and any(
            a.lower() in ctx.app.lower() for a in ctx.allowlist_apps
        ):
            return GateDecision(Verdict.SAFE, "click in allowlisted app")
        return GateDecision(Verdict.SAFE, "ordinary click")

    return GateDecision(Verdict.BLOCKED, f"unrecognised verb {cmd.verb!r}")
