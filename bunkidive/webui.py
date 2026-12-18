"""Web interface: conversation-first, Skydive-style, fully local.

`bunkidive ui --web` serves a single-page interface from 127.0.0.1
(stdlib http.server — zero extra install, never bound beyond
localhost). The conversation IS the interface: what you say (voice
transcript or typed) and what the agent says/does appear as large
chat bubbles, with live captions overlaid on a prominent screen view
where a companion cursor flies to each target. Safety badges,
confirm cards and blocked bubbles live inside the conversation;
the raw command feed, audit log and settings sit in a Details
drawer. Guide mode points and narrates, never clicks.

`bunkidive ui --web --demo` runs the same interface against a scripted
planner and fake frames — no Ollama, no screen capture, always
dry-run — so the interface can be tried (and shown) anywhere.

The Tkinter overlay (ui.py) remains as a fallback.
"""
from __future__ import annotations

import json
import re
import struct
import threading
import time
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .agent import Agent, display_command
from .narration import confirm_question, narrate
from .audit import AuditLog
from .capture import Frame, downscale_png
from .config import Config
from .config import effective_frame_edge, effective_model
from .executor import DryRunExecutor, ModeExecutor
from .planner import FakePlanner, make_planner, parse_reply
from .providers import (PROVIDERS, get_provider, is_api, mask_key,
                        privacy_warning, resolve_api_key, save_api_key)
from .presets import load_presets
from .webpage import PAGE

SPEEDS = {"calm": 1.2, "normal": 0.35, "fast": 0.05}
MODES = ("auto", "screen", "browser", "program")


def _model_matrix() -> list[dict]:
    try:
        from .models import matrix_for_ui
        return matrix_for_ui()
    except Exception:  # noqa: BLE001 - UI must still load
        return []
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$")
MAX_TASK_LEN = 2000
MAX_FEED = 200
MAX_CONVERSATION = 120


# ---------------------------------------------------------------- demo bits
def _fake_png(width: int = 640, height: int = 400, tick: int = 0) -> bytes:
    """A tiny gradient 'screenshot' PNG, stdlib only (demo frames)."""
    rows = []
    for y in range(height):
        row = bytearray(b"\x00")
        for x in range(width):
            r = 16 + (x * 40 // width)
            g = 22 + (y * 30 // height)
            b = 48 + ((x + y + tick * 37) % 60)
            if 40 < x < 600 and 60 + (tick % 5) * 52 < y < 104 + (tick % 5) * 52:
                r, g, b = 38, 52, 92          # a highlighted "job card"
            if y < 34:
                r, g, b = 24, 30, 48          # browser chrome bar
            row += bytes((r, g, b))
        rows.append(bytes(row))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
            + chunk(b"IEND", b""))


DEMO_REPLIES = [
    '# intent: click the browser address bar\nclick 512 96',
    '# intent: type the SEEK site name\ntype "au.seek.com"',
    '# intent: go to the site\npress enter',
    '# intent: open saved jobs / shortlist\nclick 388 420',
    '# intent: type the account password to sign in\ntype "demo-password-123"',
    '# intent: click the Send application button\nclick 640 512',
    'done "3 new AI engineer roles in your saved jobs; nothing applied to."',
]


class DemoPlanner(FakePlanner):
    """Scripted planner, streamed token-by-token like the real one so
    the latency chips animate in demo mode too."""

    def __init__(self, delay_s: float = 0.9):
        super().__init__(list(DEMO_REPLIES), chunk_chars=7,
                         chunk_delay_s=max(0.01, delay_s / 28))
        self.delay_s = delay_s

    def health(self):
        return True, "demo planner (simulated)"


class DemoCapture:
    def __init__(self):
        self._tick = 0

    def grab(self) -> Frame:
        self._tick += 1
        return Frame(png_bytes=_fake_png(tick=self._tick),
                     width=640, height=400,
                     monitor_width=1920, monitor_height=1080)


class MemoryAudit:
    """Audit sink for demo mode — nothing touches the real log."""

    def __init__(self):
        self.entries: list[dict] = []

    def record(self, **kw) -> dict:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **kw}
        self.entries.append(entry)
        return entry

    def read_all(self) -> list[dict]:
        return list(self.entries)


# ------------------------------------------------------------------- server
class WebApp:
    """State + agent wiring behind the HTTP routes. Testable headlessly."""

    def __init__(self, config: Config, demo: bool = False,
                 demo_delay: float | None = None):
        self.cfg = config
        self.demo = demo
        self.demo_delay = demo_delay
        self.lock = threading.Lock()
        self.feed: list[dict] = []
        self.conversation: list[dict] = []
        self._conv_seq = 0
        self._last_action_ts = 0.0
        self.status = ("Demo mode — simulated planner and frames, always "
                       "dry-run. Hold the talk button or type, then send."
                       if demo else
                       "Idle. Dry-run is on by default.")
        self.running = False
        self.agent: Agent | None = None
        self.frame_bytes: bytes | None = None
        self.frame_ts = 0.0
        self.pending: dict | None = None
        self._pending_event: threading.Event | None = None
        self._pending_answer = False
        self.speed = "normal"
        self._health = (demo, "demo planner" if demo else "checking…")
        self._health_ts = 0.0
        self._health_refreshing = False
        self._demo_audit = MemoryAudit()
        self.presets = load_presets()
        self.latency: dict = {}
        if not demo:
            # Warm the local model in the background so the first task
            # step isn't a cold VRAM load. API providers need no warm-up.
            threading.Thread(target=self._warm_up, daemon=True).start()

    def _warm_up(self) -> None:
        try:
            make_planner(self.cfg).warm_up()
        except Exception:  # noqa: BLE001 - best-effort
            pass

    # -- state ---------------------------------------------------------
    def _refresh_health(self) -> None:
        if self.demo or time.time() - self._health_ts < 10 \
                or self._health_refreshing:
            return
        self._health_refreshing = True

        def work():
            try:
                self._health = make_planner(self.cfg).health()
            finally:
                self._health_ts = time.time()
                self._health_refreshing = False
        threading.Thread(target=work, daemon=True).start()

    def _audit_tail(self, limit: int = 30) -> list[dict]:
        if self.demo:
            return self._demo_audit.read_all()[-limit:]
        try:
            return AuditLog(self.cfg.audit_path).read_all()[-limit:]
        except Exception:  # noqa: BLE001 - a corrupt line shouldn't 500 the UI
            return []

    def snapshot(self) -> dict:
        self._refresh_health()
        provider = get_provider(self.cfg.provider)
        key = resolve_api_key(provider.id) if not self.demo else ""
        with self.lock:
            return {
                "demo": self.demo,
                "ollama_ok": self._health[0],
                "ollama_detail": self._health[1],
                "provider": provider.id,
                "provider_label": provider.label,
                "providers": [{"id": p.id, "label": p.label,
                               "default_model": p.default_model}
                              for p in PROVIDERS.values()],
                "api_mode": is_api(provider.id),
                "privacy_warning": privacy_warning(provider.id),
                "key_saved": bool(key),
                "key_masked": mask_key(key),
                "api_base_url": self.cfg.api_base_url,
                "latency": dict(self.latency),
                "model": effective_model(self.cfg),
                "dry_run": True if self.demo else self.cfg.dry_run,
                "speed": self.speed,
                "running": self.running,
                "status": self.status,
                "feed": list(self.feed),
                "conversation": list(self.conversation),
                "guide": bool(getattr(self.cfg, "guide_mode", False)),
                "mode": getattr(self.cfg, "mode", "auto"),
                "active_mode": getattr(self.agent, "mode", "screen")
                if self.agent else "screen",
                "fallback_chain": getattr(self.cfg, "fallback_chain", ""),
                "models": _model_matrix(),
                "agent_state": self._agent_state_locked(),
                "pending": (dict(self.pending) if self.pending else None),
                "presets": self.presets,
                "audit": self._audit_tail(),
                "frame_ts": self.frame_ts,
            }

    def _agent_state_locked(self) -> str:
        """Floating-pill state: idle|thinking|acting|waiting."""
        if self.pending:
            return "waiting"
        if not self.running:
            return "idle"
        if time.time() - self._last_action_ts < 1.6:
            return "acting"
        return "thinking"

    def _say(self, role: str, text: str, **extra) -> dict:
        """Append a conversation bubble (call with lock held)."""
        self._conv_seq += 1
        msg = {"cid": self._conv_seq, "ts": time.time(), "role": role,
               "text": text, **extra}
        self.conversation.append(msg)
        del self.conversation[:-MAX_CONVERSATION]
        return msg

    # -- callbacks from the agent --------------------------------------
    def _on_status(self, msg: str) -> None:
        with self.lock:
            self.status = msg

    def _on_frame(self, frame: Frame) -> None:
        png, _w, _h = downscale_png(frame.png_bytes, 760)
        with self.lock:
            self.frame_bytes = png
            self.frame_ts = time.time()

    def _on_command(self, event: dict) -> None:
        with self.lock:
            if event.get("state") == "executed":
                self._last_action_ts = time.time()
            for i, old in enumerate(self.feed):
                if old["id"] == event["id"]:
                    self.feed[i] = event
                    break
            else:
                self.feed.append(event)
                del self.feed[:-MAX_FEED]
            # Same event as a conversation bubble, updated in place
            # (pending confirm -> approved/declined keeps one bubble).
            bubble = {
                "cid": f"cmd-{event['id']}", "ts": event["ts"],
                "role": "agent", "text": event.get("narration", ""),
                "command": event["command"], "intent": event["intent"],
                "verdict": event["verdict"],
                "reason": event["reason"],
                "outcome": event["outcome"], "state": event["state"],
                "target": event.get("target"), "guide": event.get("guide"),
                "instant": event.get("instant", False),
                "provider": event.get("provider", ""),
                "model": event.get("model", ""),
                "mode": event.get("mode", ""),
                "timing": event.get("timing", {}),
            }
            if event.get("timing", {}).get("total_ms") is not None and \
                    event.get("state") == "executed":
                self.latency = {**event["timing"],
                                "instant": event.get("instant", False),
                                "provider": event.get("provider", "")}
            for i, old in enumerate(self.conversation):
                if old.get("cid") == bubble["cid"]:
                    self.conversation[i] = bubble
                    return
            self.conversation.append(bubble)
            del self.conversation[:-MAX_CONVERSATION]

    def _confirm(self, step, reason: str) -> bool:
        event = threading.Event()
        with self.lock:
            self.pending = {
                "id": self.agent._event_seq if self.agent else 0,
                "command": display_command(step.command, "confirm"),
                "intent": step.intent,
                "reason": reason,
                "question": confirm_question(step.command, step.intent,
                                             reason),
                "narration": narrate(step.command, step.intent, "confirm",
                                     reason, "pending",
                                     guide=bool(getattr(
                                         self.cfg, "guide_mode", False))),
                "deadline": time.time() + self.cfg.confirm_timeout_s,
            }
            self._pending_event = event
            self._pending_answer = False
        answered = event.wait(timeout=self.cfg.confirm_timeout_s)
        with self.lock:
            answer = self._pending_answer if answered else False
            self.pending = None
            self._pending_event = None
        return bool(answer)

    # -- actions ---------------------------------------------------------
    def apply_settings(self, data: dict) -> tuple[int, dict]:
        speed = str(data.get("speed", self.speed))
        if speed not in SPEEDS:
            return 400, {"error": "Speed must be calm, normal or fast."}
        mode = str(data.get("mode", getattr(self.cfg, "mode", "auto")))
        if mode not in MODES:
            return 400, {"error": "Mode must be auto, screen, browser "
                                  "or program."}
        fallback = str(data.get(
            "fallback_chain",
            getattr(self.cfg, "fallback_chain", ""))).strip()
        if len(fallback) > 300:
            return 400, {"error": "Fallback chain is too long."}
        if fallback:
            try:
                from .models import parse_fallback_chain
                for pid, _m in parse_fallback_chain(fallback):
                    get_provider(pid)
            except ValueError as exc:
                return 400, {"error": f"Fallback chain: {exc}"}
        provider_id = str(data.get("provider", self.cfg.provider)).strip()
        try:
            provider = get_provider(provider_id)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        model = str(data.get("model", "")).strip()
        if model and not _MODEL_RE.match(model):
            return 400, {"error": "Model name looks invalid."}
        base_url = str(data.get("api_base_url", self.cfg.api_base_url)).strip()
        if base_url and not base_url.startswith(("http://", "https://")):
            return 400, {"error": "Base URL must start with http:// or https://"}
        api_key = str(data.get("api_key", "")).strip()
        with self.lock:
            if self.running:
                return 409, {"error": "Settings are locked while a task runs "
                                      "— STOP first."}
            self.cfg.provider = provider.id
            if provider.kind == "ollama":
                if model:
                    self.cfg.model = model
            else:
                self.cfg.provider_model = model
                self.cfg.api_base_url = base_url
                if api_key and not self.demo:
                    # Stored only on this PC; never echoed back.
                    save_api_key(provider.id, api_key)
            self.cfg.mode = mode
            self.cfg.fallback_chain = fallback
            self.cfg.dry_run = bool(data.get("dry_run", self.cfg.dry_run))
            if "guide" in data:
                self.cfg.guide_mode = bool(data["guide"])
            self.cfg.step_pause_s = SPEEDS[speed]
            self.speed = speed
            self._health_ts = 0.0     # re-check health for the new setup
        if not self.demo and provider.kind == "ollama":
            threading.Thread(target=self._warm_up, daemon=True).start()
        return 200, {"ok": True,
                     "privacy_warning": privacy_warning(provider.id)}

    def start_task(self, data: dict) -> tuple[int, dict]:
        task = str(data.get("task", "")).strip()
        if not task:
            return 400, {"error": "Type a task first — or tap a preset."}
        if len(task) > MAX_TASK_LEN:
            return 400, {"error": f"Task is too long (max {MAX_TASK_LEN} chars)."}
        code, out = self.apply_settings(data)
        if code != 200:
            return code, out
        with self.lock:
            if self.running:
                return 409, {"error": "A task is already running — STOP it first."}
            self.running = True
            self.feed = []
            self._say("user", task,
                      source=str(data.get("source", "typed"))[:12])
            self.status = "Thinking…"
        threading.Thread(target=self._run_task, args=(task,),
                         daemon=True).start()
        return 202, {"ok": True}

    def _backends(self):
        """Browser/program backends, or (None, None) when unavailable.
        Demo mode uses mocks so mode switching is tryable anywhere."""
        if self.demo:
            from .browser import MockBrowserBackend
            from .program import MockProgramBackend
            from .semantic import Element
            browser = MockBrowserBackend([
                Element("b1", "browser", "link", "Saved jobs", "",
                        (80, 180, 260, 220), {"tag": "a"}),
                Element("b2", "browser", "button", "Apply", "",
                        (700, 560, 880, 620), {"tag": "button"}),
                Element("b3", "browser", "textbox", "Email", "",
                        (300, 300, 700, 350),
                        {"tag": "input", "type": "email"}),
                Element("b4", "browser", "textbox", "Password", "",
                        (300, 380, 700, 430),
                        {"tag": "input", "type": "password"}),
            ], page_text="SEEK saved jobs — AI Engineer roles in Melbourne.")
            program = MockProgramBackend({"Excel": [
                Element("p1", "program", "button", "Save", "",
                        (60, 60, 140, 100), {"window": "Excel"}),
                Element("p2", "program", "textbox", "Name Box", "",
                        (60, 140, 240, 180), {"window": "Excel"}),
            ]})
            return browser, program
        browser = program = None
        try:
            from .browser import make_browser_backend
            browser = make_browser_backend(self.cfg.browser_cdp_url)
        except Exception:  # noqa: BLE001 - vision fallback
            browser = None
        if getattr(self.cfg, "program_enabled", True):
            try:
                from .program import make_program_backend
                program = make_program_backend()
            except Exception:  # noqa: BLE001
                program = None
        return browser, program

    def _build_agent(self) -> Agent:
        if self.demo:
            self.cfg.dry_run = True
            delay = (self.demo_delay if self.demo_delay is not None
                     else max(0.3, self.cfg.step_pause_s + 0.3))
            browser, program = self._backends()
            return Agent(self.cfg, DemoPlanner(delay), DemoCapture(),
                         ModeExecutor(DryRunExecutor(), browser, program,
                                      dry_run=True),
                         audit=self._demo_audit,
                         confirm=self._confirm, status=self._on_status,
                         on_command=self._on_command, on_frame=self._on_frame,
                         browser=browser, program=program)
        planner = make_planner(self.cfg)
        ok, detail = planner.health()
        self._health = (ok, detail)
        self._health_ts = time.time()
        if not ok:
            raise RuntimeError(detail)
        from .capture import ScreenCapture
        from .executor import PyAutoGuiExecutor
        capture = ScreenCapture(self.cfg.monitor,
                                effective_frame_edge(self.cfg),
                                jpeg_quality=self.cfg.jpeg_quality)
        # Guide mode only points/draws and narrates — never clicks.
        base = (DryRunExecutor()
                if (self.cfg.dry_run or self.cfg.guide_mode)
                else PyAutoGuiExecutor())
        browser, program = self._backends()
        executor = ModeExecutor(
            base, browser, program,
            dry_run=bool(self.cfg.dry_run or self.cfg.guide_mode))
        return Agent(self.cfg, planner, capture, executor,
                     confirm=self._confirm, status=self._on_status,
                     on_command=self._on_command, on_frame=self._on_frame,
                     browser=browser, program=program)

    def _run_task(self, task: str) -> None:
        try:
            self.agent = self._build_agent()
            result = self.agent.run(task)
            if result.status in ("stopped", "error", "max_steps"):
                with self.lock:
                    self._say("agent", result.summary or result.status,
                              verdict="ask" if result.status != "error"
                              else "blocked", state=result.status)
            self._on_status(
                f"{result.status}: {result.summary} "
                f"({result.steps_executed} executed, "
                f"{result.steps_blocked} blocked, "
                f"{result.steps_declined} declined)")
        except Exception as exc:  # noqa: BLE001 - surface, don't crash server
            self._on_status(f"error: {exc}")
        finally:
            with self.lock:
                self.running = False
                self.pending = None

    def answer_confirm(self, data: dict) -> tuple[int, dict]:
        with self.lock:
            if not self.pending or self._pending_event is None:
                return 409, {"error": "Nothing is waiting for confirmation."}
            if data.get("id") != self.pending["id"]:
                return 409, {"error": "That confirmation is no longer current."}
            self._pending_answer = bool(data.get("approve"))
            self._pending_event.set()
        return 200, {"ok": True}

    def transcribe_audio(self, raw: bytes,
                         content_type: str) -> tuple[int, dict]:
        """Browser-recorded audio -> local faster-whisper transcript.

        The audio never leaves this PC. 501 with a plain-English fix
        when the optional voice extra isn't installed; the page then
        falls back to the browser's own speech recognition / typing.
        """
        if not raw:
            return 400, {"error": "No audio received."}
        if len(raw) > 12 * 1024 * 1024:
            return 413, {"error": "Recording too long — keep it under a minute."}
        suffix = ".webm" if "webm" in content_type else ".wav"
        try:
            from .voice import VoiceInput
            voice = VoiceInput(self.cfg.whisper_model)
        except RuntimeError as exc:
            return 501, {"error": str(exc)}
        import os
        import tempfile
        path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix,
                                             delete=False) as fh:
                fh.write(raw)
                path = fh.name
            text = voice.transcribe_file(path)
        except Exception as exc:  # noqa: BLE001
            return 500, {"error": f"Transcription failed: {exc}"}
        finally:
            if path and os.path.exists(path):
                os.unlink(path)
        if not text:
            return 422, {"error": "I couldn't hear that — try again closer "
                                  "to the mic."}
        return 200, {"text": text}

    def stop(self) -> tuple[int, dict]:
        if self.agent:
            self.agent.stop()
        with self.lock:
            if self._pending_event is not None:
                self._pending_answer = False
                self._pending_event.set()
            self.status = "STOP pressed."
        return 200, {"ok": True}


def make_server(app: WebApp, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):   # keep the console clean
            pass

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"),
                       "application/json")

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(length, 65536))
                data = json.loads(raw.decode("utf-8")) if raw else {}
                return data if isinstance(data, dict) else {}
            except (ValueError, UnicodeDecodeError):
                return {}

        def do_GET(self):  # noqa: N802 - http.server API
            if self.path == "/" or self.path.startswith("/?"):
                self._send(200, PAGE.encode("utf-8"),
                           "text/html; charset=utf-8")
            elif self.path.startswith("/api/state"):
                self._json(200, app.snapshot())
            elif self.path.startswith("/api/frame"):
                with app.lock:
                    png = app.frame_bytes
                if png:
                    self._send(200, png, "image/png")
                else:
                    self._json(404, {"error": "no frame yet"})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802 - http.server API
            if self.path.split("?")[0] == "/api/voice":
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(length, 13 * 1024 * 1024))
                code, out = app.transcribe_audio(
                    raw, self.headers.get("Content-Type", ""))
                self._json(code, out)
                return
            routes = {"/api/task": app.start_task,
                      "/api/confirm": app.answer_confirm,
                      "/api/settings": app.apply_settings,
                      "/api/stop": lambda _d: app.stop()}
            handler = routes.get(self.path.split("?")[0])
            if handler is None:
                self._json(404, {"error": "not found"})
                return
            code, out = handler(self._body())
            self._json(code, out)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def _bind_global_kill_switch(app: WebApp) -> None:
    """Esc×2 / Ctrl+Alt+Q anywhere on the PC (pynput, best-effort)."""
    try:
        from pynput import keyboard
    except Exception:  # noqa: BLE001
        return
    state = {"esc": 0, "at": 0.0}

    def on_press(key):
        if key == keyboard.Key.esc:
            now = time.time()
            state["esc"] = state["esc"] + 1 if now - state["at"] < 0.8 else 1
            state["at"] = now
            if state["esc"] >= 2:
                state["esc"] = 0
                app.stop()

    try:
        keyboard.Listener(on_press=on_press, daemon=True).start()
        keyboard.GlobalHotKeys({"<ctrl>+<alt>+q": app.stop}).start()
    except Exception:  # noqa: BLE001 - hotkey is best-effort
        pass


def serve_web(config: Config, demo: bool = False, port: int | None = None,
              open_browser: bool = True) -> int:
    app = WebApp(config, demo=demo)
    server = make_server(app, port if port is not None else config.web_port)
    actual_port = server.server_address[1]
    _bind_global_kill_switch(app)
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"BunkiDive interface: {url}"
          + ("  (DEMO — simulated, always dry-run)" if demo else ""))
    print("Localhost only. Ctrl+C here, STOP in the page, or Esc twice to stop a task.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nInterface stopped.")
    finally:
        app.stop()
        server.server_close()
    return 0
