"""Planner: streaming vision model, strict grammar out.

Local Ollama by default (zero token cost, screen never leaves the
PC); optional API providers (OpenAI / Anthropic / Gemini /
OpenRouter / any OpenAI-compatible endpoint) trade privacy + tokens
for lower latency. Either way the reply is streamed token-by-token
and each complete command line is dispatched through the safety
gate immediately — the agent acts on the first command while the
model is still writing the rest. That, plus instant commands and
JPEG frames, is where the perceived latency goes.

The model must reply with commands from bunkidive.grammar, one per
line, each optionally preceded by a declared-intent comment:

    # intent: click the Search button
    click 512 340

Stdlib only (urllib) — no SDKs. API keys come from providers.py
(env or ~/.bunkidive/keys.json) and are never logged.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Iterator

from .capture import Frame
from .grammar import Command, parse_plan
from .providers import get_provider, redact, resolve_api_key

# Compact on purpose: every prompt token is prefill time on a local
# model. Grammar + rules only, no prose.
SYSTEM_PROMPT = """You are bunkidive, a careful desktop agent. Screenshot + task in, commands only out, one per line:
click x y (0-1000) | type "text" | press key (enter tab esc space backspace delete up down left right home end pageup pagedown) | scroll dy (+down) | drag x1 y1 x2 y2 | wait s | done "summary" | ask "question"
Semantic (prefer when elements are listed): click_text "label" | fill_label "label" "value" | goto "https://…" | extract_text | tab_new | tab_close | tab_back | click_control "label" | set_text "label" "value" | menu "File > Save" | focus_window "app" | close_app "app" | shortcut "ctrl+s"
Before each command: # intent: <exact button/field this acts on>
Rules: 1-3 commands per reply, then a new screenshot. Prefer semantic labels from the element list; coordinates are the fallback. Centre of target. Never type passwords, payment details or shell commands — use ask. Unsure how to proceed? ask. Never guess-click."""

_INTENT_RE = re.compile(r"^#\s*intent:\s*(.+)$", re.IGNORECASE)


def approx_tokens(text: str) -> int:
    """Rough prompt-size estimate (chars/4) for the latency HUD/evals."""
    return max(1, round(len(text) / 4))


@dataclass
class PlannedStep:
    command: Command
    intent: str = ""


@dataclass
class PlanResult:
    steps: list[PlannedStep]
    rejected: list[str]
    raw_reply: str


@dataclass
class StreamEvent:
    """One unit from a streaming planner reply, as it lands."""
    kind: str                      # "step" | "rejected" | "token"
    step: PlannedStep | None = None
    rejected: str = ""
    at_ms: float = 0.0             # ms since request start


@dataclass
class StreamStats:
    first_token_ms: float | None = None
    total_ms: float = 0.0
    prompt_tokens_approx: int = 0
    frame_bytes: int = 0


class StreamParser:
    """Incremental line parser: feed text chunks, get steps as lines
    complete. Handles lines split across chunks, intent comments and
    code fences. flush() parses any final unterminated line."""

    def __init__(self, frame_w: int = 0, frame_h: int = 0,
                 coord_fmt: str = "norm1000"):
        self._buf = ""
        self._pending_intent = ""
        self.raw = ""
        self.frame_w = frame_w
        self.frame_h = frame_h
        self.coord_fmt = coord_fmt

    def feed(self, chunk: str) -> list[StreamEvent]:
        self.raw += chunk
        self._buf += chunk
        events: list[StreamEvent] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            events.extend(self._line(line))
        return events

    def flush(self) -> list[StreamEvent]:
        events = self._line(self._buf) if self._buf.strip() else []
        self._buf = ""
        return events

    def _line(self, line: str) -> list[StreamEvent]:
        stripped = line.strip()
        if not stripped or stripped.startswith("```"):
            return []
        m = _INTENT_RE.match(stripped)
        if m:
            self._pending_intent = m.group(1).strip()
            return []
        if stripped.startswith("#"):
            return []
        # Grounding normalisation: models speak different coordinate
        # dialects (0-1000, 0-1, pixels, [x, y], JSON). Canonicalise
        # click/drag lines before the strict grammar sees them;
        # out-of-range points are rejected so the planner replans.
        try:
            from .grounding import GroundingError, normalise_line
            stripped = normalise_line(stripped, self.frame_w,
                                      self.frame_h, self.coord_fmt)
        except Exception:  # noqa: BLE001 - any dialect failure = reject
            return [StreamEvent("rejected", rejected=stripped)]
        commands, bad = parse_plan(stripped)
        events = [StreamEvent("rejected", rejected=b) for b in bad]
        for cmd in commands:
            events.append(StreamEvent(
                "step", step=PlannedStep(cmd, self._pending_intent)))
            self._pending_intent = ""
        return events


def parse_reply(text: str) -> PlanResult:
    """Batch parse (compat): split a full reply into steps + rejected."""
    parser = StreamParser()
    events = parser.feed(text) + parser.flush()
    return PlanResult(
        steps=[e.step for e in events if e.kind == "step" and e.step],
        rejected=[e.rejected for e in events if e.kind == "rejected"],
        raw_reply=text)


def build_user_text(task: str, history: list[str], history_n: int = 5,
                    frame_unchanged: bool = False, context: str = "",
                    mode: str = "screen") -> str:
    """Compact user turn: task + mode/elements + last-N history."""
    user = f"Task: {task}\nMode: {mode}\n"
    if context:
        user += context.rstrip() + "\n"
    recent = [h[:110] for h in history[-history_n:]] if history else []
    if recent:
        user += "Done: " + " | ".join(recent) + "\n"
    if frame_unchanged:
        user += ("Screen unchanged since the last screenshot (not resent). "
                 "Act from history, wait, or ask.\n")
    user += "Next step?"
    return user


class BasePlanner:
    provider_id = "local"
    provider_label = "Local (Ollama)"
    model = ""
    coord_fmt = "norm1000"
    profile = None

    def __init__(self):
        self.stats = StreamStats()

    def plan(self, task: str, frame: Frame | None,
             history: list[str]) -> PlanResult:
        steps, rejected = [], []
        for event in self.plan_stream(task, frame, history):
            if event.kind == "step" and event.step:
                steps.append(event.step)
            elif event.kind == "rejected":
                rejected.append(event.rejected)
        return PlanResult(steps, rejected, "")

    def plan_stream(self, task: str, frame: Frame | None,
                    history: list[str],
                    frame_unchanged: bool = False, context: str = "",
                    mode: str = "screen") -> Iterator[StreamEvent]:
        raise NotImplementedError

    def health(self) -> tuple[bool, str]:
        return True, "planner ready"

    def warm_up(self) -> None:
        """Preload the model so the first real step isn't a cold start."""


class OllamaPlanner(BasePlanner):
    """Local planner. Streaming NDJSON from /api/chat, keep_alive so
    the model stays resident in VRAM between steps."""

    provider_id = "local"
    provider_label = "Local (Ollama)"

    def __init__(self, url: str = "http://127.0.0.1:11434",
                 model: str = "qwen3-vl:8b", timeout_s: float = 120.0,
                 temperature: float = 0.1, keep_alive: str = "30m",
                 max_output_tokens: int = 220, history_n: int = 5):
        super().__init__()
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.temperature = temperature
        self.keep_alive = keep_alive
        self.max_output_tokens = max_output_tokens
        self.history_n = history_n

    def _payload(self, task, frame, history, frame_unchanged, context='', mode='screen'):
        user = build_user_text(task, history, self.history_n, frame_unchanged, context, mode)
        message: dict = {"role": "user", "content": user}
        images = []
        if frame is not None:
            images.append(frame.image_b64)
            if frame.crop_b64:
                images.append(frame.crop_b64)
        if images:
            message["images"] = images
        return {
            "model": self.model,
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": {"temperature": self.temperature,
                        "num_predict": self.max_output_tokens},
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         message],
        }, user

    def plan_stream(self, task, frame, history,
                    frame_unchanged=False, context="", mode="screen") -> Iterator[StreamEvent]:
        payload, user = self._payload(task, frame, history, frame_unchanged, context, mode)
        self.stats = StreamStats(
            prompt_tokens_approx=approx_tokens(SYSTEM_PROMPT + user),
            frame_bytes=len(frame.image_bytes) if frame else 0)
        req = urllib.request.Request(
            f"{self.url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        parser = StreamParser(frame.width if frame else 0,
                              frame.height if frame else 0, self.coord_fmt)
        t0 = time.perf_counter()
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout_s)
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Cannot reach Ollama at {self.url} — is it running? "
                f"(ollama serve; then: ollama pull {self.model})") from exc
        with resp:
            for raw_line in resp:
                if not raw_line.strip():
                    continue
                try:
                    chunk = json.loads(raw_line.decode("utf-8"))
                except ValueError:
                    continue
                text = chunk.get("message", {}).get("content", "")
                if not text:
                    continue
                now_ms = (time.perf_counter() - t0) * 1000
                if self.stats.first_token_ms is None:
                    self.stats.first_token_ms = now_ms
                    yield StreamEvent("token", at_ms=now_ms)
                for event in parser.feed(text):
                    event.at_ms = now_ms
                    yield event
                if chunk.get("done"):
                    break
        now_ms = (time.perf_counter() - t0) * 1000
        self.stats.total_ms = now_ms
        for event in parser.flush():
            event.at_ms = now_ms
            yield event

    def warm_up(self) -> None:
        """Load the model into VRAM now, not on the first task step."""
        payload = {"model": self.model, "stream": False,
                   "keep_alive": self.keep_alive,
                   "messages": [{"role": "user", "content": "ok"}],
                   "options": {"num_predict": 1}}
        req = urllib.request.Request(
            f"{self.url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                resp.read()
        except Exception:  # noqa: BLE001 - warm-up is best-effort
            pass

    def health(self) -> tuple[bool, str]:
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags",
                                        timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return False, f"Ollama unreachable at {self.url}: {exc}"
        names = [m.get("name", "") for m in data.get("models", [])]
        base = self.model.split(":")[0]
        if any(n == self.model or n.startswith(base + ":") for n in names):
            return True, f"Ollama up, model {self.model} available"
        return False, (f"Ollama up but {self.model} not pulled — "
                       f"run: ollama pull {self.model} (have: {names or 'none'})")


class ApiPlanner(BasePlanner):
    """API planner for speed: OpenAI-compatible SSE (OpenAI, Gemini,
    OpenRouter, custom) or Anthropic native streaming.

    Screen images go to the provider — the UI warns about that in
    plain English whenever this planner is selected. The key is read
    from providers.resolve_api_key and never logged or echoed.
    """

    def __init__(self, provider_id: str, model: str = "",
                 base_url: str = "", api_key: str | None = None,
                 timeout_s: float = 60.0, temperature: float = 0.1,
                 max_output_tokens: int = 220, history_n: int = 5):
        super().__init__()
        self.provider = get_provider(provider_id)
        self.provider_id = self.provider.id
        self.provider_label = self.provider.label
        self.model = model or self.provider.default_model
        self.base_url = (base_url or self.provider.base_url).rstrip("/")
        self._api_key = (api_key if api_key is not None
                         else resolve_api_key(self.provider_id))
        self.timeout_s = timeout_s
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.history_n = history_n

    # -- request shaping (pure; unit-tested with mocked HTTP) ----------
    def build_request(self, task, frame, history,
                      frame_unchanged=False, context='', mode='screen') -> tuple[str, dict, dict]:
        """(url, headers, payload) for the streaming call."""
        user = build_user_text(task, history, self.history_n, frame_unchanged, context, mode)
        if self.provider.kind == "anthropic":
            content: list = []
            if frame is not None:
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": frame.mime,
                    "data": frame.image_b64}})
                if frame.crop_b64:
                    content.append({"type": "image", "source": {
                        "type": "base64", "media_type": "image/jpeg",
                        "data": frame.crop_b64}})
            content.append({"type": "text", "text": user})
            payload = {"model": self.model, "stream": True,
                       "max_tokens": self.max_output_tokens,
                       "temperature": self.temperature,
                       "system": SYSTEM_PROMPT,
                       "messages": [{"role": "user", "content": content}]}
            headers = {"Content-Type": "application/json",
                       "x-api-key": self._api_key,
                       "anthropic-version": "2023-06-01"}
            return f"{self.base_url}/messages", headers, payload
        # OpenAI-compatible chat completions
        content = [{"type": "text", "text": user}]
        if frame is not None:
            content.append({"type": "image_url", "image_url": {
                "url": f"data:{frame.mime};base64,{frame.image_b64}",
                "detail": "high"}})
            if frame.crop_b64:
                content.append({"type": "image_url", "image_url": {
                    "url": f"data:image/jpeg;base64,{frame.crop_b64}",
                    "detail": "high"}})
        payload = {"model": self.model, "stream": True,
                   "temperature": self.temperature,
                   "max_tokens": self.max_output_tokens,
                   "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                {"role": "user", "content": content}]}
        headers = {"Content-Type": "application/json",
                   "Authorization": f"Bearer {self._api_key}"}
        return f"{self.base_url}/chat/completions", headers, payload

    def _delta_text(self, data: dict) -> str:
        if self.provider.kind == "anthropic":
            if data.get("type") == "content_block_delta":
                return data.get("delta", {}).get("text", "") or ""
            return ""
        choices = data.get("choices") or []
        if choices:
            return choices[0].get("delta", {}).get("content", "") or ""
        return ""

    def plan_stream(self, task, frame, history,
                    frame_unchanged=False, context="", mode="screen") -> Iterator[StreamEvent]:
        if not self.base_url:
            raise RuntimeError(
                "Custom provider needs a base URL (api_base_url in config "
                "or the interface settings).")
        if not self._api_key:
            raise RuntimeError(
                f"No API key for {self.provider_label} — add one in the "
                f"interface settings or set {self.provider.env_vars[0]}.")
        if not self.model:
            raise RuntimeError(f"No model set for {self.provider_label}.")
        url, headers, payload = self.build_request(
            task, frame, history, frame_unchanged, context, mode)
        user = build_user_text(task, history, self.history_n, frame_unchanged, context, mode)
        self.stats = StreamStats(
            prompt_tokens_approx=approx_tokens(SYSTEM_PROMPT + user),
            frame_bytes=len(frame.image_bytes) if frame else 0)
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers=headers, method="POST")
        parser = StreamParser(frame.width if frame else 0,
                              frame.height if frame else 0, self.coord_fmt)
        t0 = time.perf_counter()
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout_s)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            raise RuntimeError(redact(
                f"{self.provider_label} API error {exc.code}: {body}",
                self._api_key)) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Cannot reach {self.provider_label} API: {exc.reason}"
            ) from exc
        with resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data_text = line[5:].strip()
                if data_text == "[DONE]":
                    break
                try:
                    data = json.loads(data_text)
                except ValueError:
                    continue
                text = self._delta_text(data)
                if not text:
                    continue
                now_ms = (time.perf_counter() - t0) * 1000
                if self.stats.first_token_ms is None:
                    self.stats.first_token_ms = now_ms
                    yield StreamEvent("token", at_ms=now_ms)
                for event in parser.feed(text):
                    event.at_ms = now_ms
                    yield event
        now_ms = (time.perf_counter() - t0) * 1000
        self.stats.total_ms = now_ms
        for event in parser.flush():
            event.at_ms = now_ms
            yield event

    def health(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, (f"No API key for {self.provider_label} yet — "
                           "add one in settings (stored only on this PC).")
        if not self.base_url:
            return False, "Custom provider needs a base URL."
        if not self.model:
            return False, f"No model set for {self.provider_label}."
        return True, (f"{self.provider_label} configured, model "
                      f"{self.model} (key saved on this PC)")


def _make_one(cfg, provider_id: str, model: str) -> BasePlanner:
    from .models import profile_for
    provider = get_provider(provider_id)
    profile = profile_for(provider.id, model or provider.default_model)
    if provider.kind == "ollama":
        planner: BasePlanner = OllamaPlanner(
            cfg.ollama_url, model or cfg.model or provider.default_model,
            cfg.planner_timeout_s, cfg.temperature,
            keep_alive=cfg.keep_alive,
            max_output_tokens=min(cfg.max_output_tokens, profile.max_tokens)
            if profile.max_tokens else cfg.max_output_tokens,
            history_n=cfg.history_n)
    else:
        planner = ApiPlanner(
            provider.id, model=model or cfg.provider_model
            or provider.default_model,
            base_url=cfg.api_base_url, timeout_s=cfg.planner_timeout_s,
            temperature=cfg.temperature,
            max_output_tokens=min(cfg.max_output_tokens, profile.max_tokens)
            if profile.max_tokens else cfg.max_output_tokens,
            history_n=cfg.history_n)
    planner.profile = profile
    planner.coord_fmt = profile.coord_format
    planner.provider_label = f"{provider.label} · {planner.model}"
    return planner


def make_planner(cfg) -> BasePlanner:
    """Planner for the configured provider, wrapped in the configured
    fallback chain (cfg.fallback_chain) when one is set."""
    from .config import effective_model
    from .models import parse_fallback_chain
    primary = _make_one(cfg, cfg.provider, effective_model(cfg))
    chain = parse_fallback_chain(getattr(cfg, "fallback_chain", "") or "")
    # Drop chain entries identical to the primary.
    chain = [(pid, m) for pid, m in chain
             if not (pid == primary.provider_id and
                     (not m or m == primary.model))]
    if not chain:
        return primary
    planners = [primary] + [_make_one(cfg, pid, m) for pid, m in chain]
    return FallbackPlanner(planners)


class FallbackPlanner(BasePlanner):
    """Try planners in order; switch when one stalls, errors, or
    speaks outside the grammar twice with no usable step.

    Switching only happens before any step from the failing reply has
    been dispatched — never replay a half-executed plan on another
    model. on_switch(from_label, to_label, reason) lets the agent
    narrate the change in the conversation.
    """

    def __init__(self, planners: list[BasePlanner]):
        super().__init__()
        if not planners:
            raise ValueError("FallbackPlanner needs at least one planner")
        self.planners = planners
        self.index = 0
        self.on_switch = None          # callable(from, to, reason)
        self.switches: list[tuple[str, str, str]] = []

    @property
    def current(self) -> BasePlanner:
        return self.planners[self.index]

    @property
    def provider_id(self):  # type: ignore[override]
        return self.current.provider_id

    @property
    def provider_label(self):  # type: ignore[override]
        return self.current.provider_label

    @property
    def model(self):  # type: ignore[override]
        return self.current.model

    @property
    def coord_fmt(self):  # type: ignore[override]
        return self.current.coord_fmt

    def health(self) -> tuple[bool, str]:
        return self.current.health()

    def warm_up(self) -> None:
        self.current.warm_up()

    def _switch(self, reason: str) -> bool:
        if self.index + 1 >= len(self.planners):
            return False
        old = self.current.provider_label
        self.index += 1
        new = self.current.provider_label
        self.switches.append((old, new, reason))
        if self.on_switch:
            self.on_switch(old, new, reason)
        return True

    def plan_stream(self, task, frame, history, frame_unchanged=False,
                    context="", mode="screen") -> Iterator[StreamEvent]:
        while True:
            planner = self.current
            steps = rejected = 0
            try:
                for event in planner.plan_stream(
                        task, frame, history,
                        frame_unchanged=frame_unchanged, context=context,
                        mode=mode):
                    if event.kind == "step":
                        steps += 1
                    elif event.kind == "rejected":
                        rejected += 1
                    yield event
            except RuntimeError as exc:
                if steps == 0 and self._switch(f"stalled/errored: {exc}"):
                    continue
                raise
            self.stats = planner.stats
            if steps == 0 and rejected >= 2 and self._switch(
                    "replied outside the command grammar twice"):
                continue
            return


class FakePlanner(BasePlanner):
    """Scripted planner for evals/tests/demo. Replies are queued strings;
    streaming chunks them so the dispatch-as-it-lands path is exercised.
    plan_stream routes through self.plan so test monkeypatches apply."""

    provider_id = "local"
    provider_label = "Local (Ollama)"

    def __init__(self, replies: list[str], chunk_chars: int = 9,
                 chunk_delay_s: float = 0.0):
        super().__init__()
        self._replies = list(replies)
        self.calls: list[tuple[str, bool]] = []
        self.chunk_chars = chunk_chars
        self.chunk_delay_s = chunk_delay_s
        self.model = "fake"

    def plan(self, task: str, frame: Frame | None,
             history: list[str]) -> PlanResult:
        self.calls.append((task, frame is not None))
        if not self._replies:
            return parse_reply('done "no more scripted steps"')
        return parse_reply(self._replies.pop(0))

    def plan_stream(self, task, frame, history,
                    frame_unchanged=False, context="", mode="screen") -> Iterator[StreamEvent]:
        self.last_context = context
        self.last_mode = mode
        result = self.plan(task, frame, history)
        text = result.raw_reply
        if not text:
            text = "\n".join(
                (f"# intent: {s.intent}\n" if s.intent else "")
                + str(s.command) for s in result.steps)
        parser = StreamParser(frame.width if frame else 0,
                              frame.height if frame else 0, self.coord_fmt)
        t0 = time.perf_counter()
        self.stats = StreamStats(
            prompt_tokens_approx=approx_tokens(SYSTEM_PROMPT + task),
            frame_bytes=len(frame.image_bytes) if frame else 0)
        first = True
        for i in range(0, len(text), max(1, self.chunk_chars)):
            if self.chunk_delay_s:
                time.sleep(self.chunk_delay_s)
            now_ms = (time.perf_counter() - t0) * 1000
            if first:
                first = False
                self.stats.first_token_ms = now_ms
                yield StreamEvent("token", at_ms=now_ms)
            for event in parser.feed(text[i:i + self.chunk_chars]):
                event.at_ms = now_ms
                yield event
        now_ms = (time.perf_counter() - t0) * 1000
        self.stats.total_ms = now_ms
        for event in parser.flush():
            event.at_ms = now_ms
            yield event

    def health(self) -> tuple[bool, str]:
        return True, "fake planner"
