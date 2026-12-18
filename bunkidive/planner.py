"""Planner: local Ollama vision model, strict grammar out.

The model sees the task, a short history, and the current screenshot.
It must reply with commands from bunkidive.grammar, one per line, each
optionally preceded by an intent comment the safety gate can read:

    # intent: click the Search button
    click 512 340

Stdlib only (urllib) — no SDK, no API key, no cloud. Ollama must be
bound to localhost (its default); the screen never leaves the PC.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from .capture import Frame
from .grammar import Command, parse_plan

SYSTEM_PROMPT = """You are bunkidive, a careful desktop agent. You see a screenshot and a task.
Reply with commands only, one per line, from this grammar:
  click x y            (x,y normalised 0-1000)
  type "text"
  press key            (enter tab esc space backspace delete up down left right home end pageup pagedown)
  scroll dy            (positive = down)
  drag x1 y1 x2 y2
  wait seconds
  done "summary"       (task complete)
  ask "question"       (you need the human)
Before each command, add a comment line: # intent: <what this does, naming the exact button/field>
Rules:
- One small step at a time. Prefer 1-3 commands per reply, then you will see a new screenshot.
- Never type passwords, payment details, or shell commands. If a task needs them, use ask.
- If you cannot see how to proceed, use ask. Do not guess-click.
- Coordinates refer to the centre of the target element."""

_INTENT_RE = re.compile(r"^#\s*intent:\s*(.+)$", re.IGNORECASE)


@dataclass
class PlannedStep:
    command: Command
    intent: str = ""


@dataclass
class PlanResult:
    steps: list[PlannedStep]
    rejected: list[str]
    raw_reply: str


def parse_reply(text: str) -> PlanResult:
    """Split a planner reply into (intent, command) steps + rejected lines."""
    steps: list[PlannedStep] = []
    rejected: list[str] = []
    pending_intent = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("```"):
            continue
        m = _INTENT_RE.match(stripped)
        if m:
            pending_intent = m.group(1).strip()
            continue
        if stripped.startswith("#"):
            continue
        commands, bad = parse_plan(stripped)
        if bad:
            rejected.extend(bad)
        for cmd in commands:
            steps.append(PlannedStep(cmd, pending_intent))
            pending_intent = ""
    return PlanResult(steps, rejected, text)


class OllamaPlanner:
    def __init__(self, url: str = "http://127.0.0.1:11434",
                 model: str = "qwen3-vl:8b", timeout_s: float = 120.0,
                 temperature: float = 0.1):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.temperature = temperature

    def plan(self, task: str, frame: Frame | None,
             history: list[str]) -> PlanResult:
        user = f"Task: {task}\n"
        if history:
            user += "Already done:\n" + "\n".join(f"- {h}" for h in history[-8:]) + "\n"
        user += "What is the next step?"
        message: dict = {"role": "user", "content": user}
        if frame is not None:
            message["images"] = [frame.b64]
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": self.temperature},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                message,
            ],
        }
        req = urllib.request.Request(
            f"{self.url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Cannot reach Ollama at {self.url} — is it running? "
                f"(ollama serve; then: ollama pull {self.model})"
            ) from exc
        reply = data.get("message", {}).get("content", "")
        return parse_reply(reply)

    def health(self) -> tuple[bool, str]:
        """(ok, detail) — is Ollama up and is the model pulled?"""
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags",
                                        timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - report, don't crash UI
            return False, f"Ollama unreachable at {self.url}: {exc}"
        names = [m.get("name", "") for m in data.get("models", [])]
        if any(n == self.model or n.startswith(self.model + ":")
               or self.model.startswith(n.split(":")[0]) and n.startswith(
                   self.model.split(":")[0]) for n in names):
            return True, f"Ollama up, model {self.model} available"
        return False, (f"Ollama up but {self.model} not pulled — "
                       f"run: ollama pull {self.model} (have: {names or 'none'})")


class FakePlanner:
    """Scripted planner for evals/tests. Replies are queued strings."""

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls: list[tuple[str, bool]] = []

    def plan(self, task: str, frame: Frame | None,
             history: list[str]) -> PlanResult:
        self.calls.append((task, frame is not None))
        if not self._replies:
            return parse_reply('done "no more scripted steps"')
        return parse_reply(self._replies.pop(0))

    def health(self) -> tuple[bool, str]:
        return True, "fake planner"
