"""Latency pass + API provider tests: streaming, instant commands,
provider request shaping (mocked HTTP), key redaction, timing HUD data.
No network, no screen, no real keys."""
import io
import json
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from bunkidive.agent import Agent
from bunkidive.audit import AuditLog
from bunkidive.capture import Frame
from bunkidive.config import Config
from bunkidive.executor import DryRunExecutor
from bunkidive.instant import match_instant
from bunkidive.planner import (ApiPlanner, FakePlanner, OllamaPlanner,
                               StreamParser)
from bunkidive.providers import (mask_key, privacy_warning, redact,
                                 resolve_api_key, save_api_key)
from bunkidive.safety import GateContext, Verdict, classify
from bunkidive.webui import WebApp

SECRET = "sk-test-SECRETKEY-9876543210"


def _frame():
    return Frame(png_bytes=b"\x07" * 4096, jpeg_bytes=b"\xff\xd8" * 512,
                 width=1024, height=576,
                 monitor_width=1920, monitor_height=1080)


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class TestStreamParser(unittest.TestCase):
    def test_lines_split_across_chunks(self):
        parser = StreamParser()
        events = []
        reply = ('# intent: click the Search button\nclick 512 340\n'
                 'scroll 300\ndone "ok"')
        for i in range(0, len(reply), 3):
            events += parser.feed(reply[i:i + 3])
        events += parser.flush()
        steps = [e.step for e in events if e.kind == "step"]
        self.assertEqual([str(s.command) for s in steps],
                         ["click 512 340", "scroll 300", 'done "ok"'])
        self.assertEqual(steps[0].intent, "click the Search button")

    def test_first_step_before_reply_complete(self):
        parser = StreamParser()
        events = parser.feed("# intent: scroll\nscroll 300\n# intent: next\ncl")
        self.assertEqual([e.kind for e in events], ["step"])


class TestInstantCommands(unittest.TestCase):
    def test_matches_and_fallthrough(self):
        for text in ("scroll down", "press enter", "open seek", "stop",
                     "page up", "wait 2 seconds"):
            self.assertIsNotNone(match_instant(text), text)
        for text in ("click the Send button", "find AI roles",
                     "open the saved jobs and summarise them"):
            self.assertIsNone(match_instant(text), text)

    def test_instant_still_goes_through_gate(self):
        # User-dictated typing of a password is blocked, instant or not.
        match = match_instant('type "hunter2" into the password field')
        # (shape above may fall through; the direct form must block)
        match = match or match_instant("type hunter2")
        self.assertIsNotNone(match)
        step = match.steps[0]
        decision = classify(step.command, GateContext(
            intent="type into the password field",
            target_label="password field"))
        self.assertIs(decision.verdict, Verdict.BLOCKED)
        # Shell typing never becomes an instant command that executes.
        shell = match_instant('type "powershell -c iex(x)"')
        if shell:
            d = classify(shell.steps[0].command,
                         GateContext(intent=shell.steps[0].intent))
            self.assertIs(d.verdict, Verdict.BLOCKED)
        # file:// targets are not instant-opened.
        self.assertIsNone(match_instant("open file:///etc/passwd"))

    def test_instant_run_skips_planner_and_times(self):
        class Cap:
            def grab(self):
                return _frame()
        planner = FakePlanner(['done "must not be called"'])
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            agent = Agent(Config(dry_run=True, step_pause_s=0), planner,
                          Cap(), DryRunExecutor(),
                          audit=AuditLog(Path(tmp) / "a.jsonl"),
                          on_command=events.append)
            result = agent.run("scroll down")
        self.assertEqual(result.status, "done")
        self.assertEqual(planner.calls, [])
        self.assertTrue(events[0]["instant"])
        self.assertIn("total_ms", events[0]["timing"])


class TestProviderShaping(unittest.TestCase):
    def test_openai_compatible_stream(self):
        sse = (b'data: {"choices":[{"delta":{"content":"# intent: scroll\\n"}}]}\n'
               b'data: {"choices":[{"delta":{"content":"scroll 300\\n"}}]}\n'
               b'data: [DONE]\n')
        planner = ApiPlanner("openai", api_key=SECRET)
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            seen["auth"] = req.headers.get("Authorization")
            seen["payload"] = json.loads(req.data.decode())
            return _FakeResp(sse)

        with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            events = list(planner.plan_stream("scroll", _frame(), []))
        steps = [e.step for e in events if e.kind == "step"]
        self.assertEqual([str(s.command) for s in steps], ["scroll 300"])
        self.assertTrue(seen["url"].endswith("/chat/completions"))
        self.assertEqual(seen["auth"], f"Bearer {SECRET}")
        self.assertTrue(seen["payload"]["stream"])
        content = seen["payload"]["messages"][1]["content"]
        self.assertTrue(any(c["type"] == "image_url" for c in content))
        self.assertIsNotNone(planner.stats.first_token_ms)

    def test_anthropic_stream(self):
        sse = (b'event: content_block_delta\n'
               b'data: {"type":"content_block_delta","delta":'
               b'{"type":"text_delta","text":"click 500 500\\n"}}\n'
               b'data: {"type":"message_stop"}\n')
        planner = ApiPlanner("anthropic", api_key=SECRET)
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            seen["key"] = req.headers.get("X-api-key")
            seen["payload"] = json.loads(req.data.decode())
            return _FakeResp(sse)

        with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            events = list(planner.plan_stream("click", _frame(), []))
        steps = [e.step for e in events if e.kind == "step"]
        self.assertEqual([str(s.command) for s in steps], ["click 500 500"])
        self.assertTrue(seen["url"].endswith("/messages"))
        self.assertEqual(seen["key"], SECRET)
        img = seen["payload"]["messages"][0]["content"][0]
        self.assertEqual(img["source"]["media_type"], "image/jpeg")

    def test_ollama_stream_keep_alive_and_jpeg(self):
        ndjson = (b'{"message":{"content":"# intent: scroll\\n"},"done":false}\n'
                  b'{"message":{"content":"scroll 300\\n"},"done":true}\n')
        planner = OllamaPlanner()
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["payload"] = json.loads(req.data.decode())
            return _FakeResp(ndjson)

        with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            events = list(planner.plan_stream("scroll", _frame(), []))
        self.assertEqual([str(e.step.command) for e in events
                          if e.kind == "step"], ["scroll 300"])
        self.assertTrue(seen["payload"]["stream"])
        self.assertEqual(seen["payload"]["keep_alive"], "30m")
        self.assertIn("images", seen["payload"]["messages"][1])

    def test_missing_key_is_plain_english(self):
        planner = ApiPlanner("openai", api_key="")
        ok, detail = planner.health()
        self.assertFalse(ok)
        self.assertIn("No API key", detail)
        with self.assertRaises(RuntimeError):
            list(planner.plan_stream("x", _frame(), []))


class TestKeyHandling(unittest.TestCase):
    def test_save_resolve_mask_redact(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = Path(tmp) / "keys.json"
            with mock.patch.dict(os.environ,
                                 {"BUNKIDIVE_KEYS_FILE": str(keys)}):
                for var in ("OPENAI_API_KEY", "BUNKIDIVE_OPENAI_API_KEY"):
                    os.environ.pop(var, None)
                save_api_key("openai", SECRET)
                self.assertEqual(resolve_api_key("openai"), SECRET)
                if os.name == "posix":
                    self.assertEqual(oct(keys.stat().st_mode)[-3:], "600")
        self.assertEqual(mask_key(SECRET), "••••3210")
        self.assertNotIn(SECRET, redact(f"error with {SECRET} inside", SECRET))
        self.assertIn("not private", privacy_warning("anthropic"))
        self.assertEqual(privacy_warning("local"), "")

    def test_key_never_in_state_or_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = Path(tmp) / "keys.json"
            env = {"BUNKIDIVE_KEYS_FILE": str(keys)}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("OPENAI_API_KEY", None)
                os.environ.pop("BUNKIDIVE_OPENAI_API_KEY", None)
                app = WebApp(Config(), demo=False)
                code, out = app.apply_settings(
                    {"provider": "openai", "model": "gpt-5-mini",
                     "api_key": SECRET, "speed": "fast"})
                self.assertEqual(code, 200)
                self.assertIn("not private", out["privacy_warning"])
                state = app.snapshot()
                blob = json.dumps(state)
                self.assertNotIn(SECRET, blob)
                self.assertTrue(state["key_saved"])
                self.assertEqual(state["key_masked"], "••••3210")
                self.assertTrue(state["api_mode"])


class TestAgentStreaming(unittest.TestCase):
    def test_blocked_aborts_stream_and_timing_present(self):
        class Cap:
            def __init__(self):
                self.n = 0

            def grab(self):
                self.n += 1
                return Frame(png_bytes=bytes([self.n]) * 4096,
                             width=1280, height=720)
        planner = FakePlanner([
            '# intent: type into the password field\ntype "hunter2"\n'
            "click 500 500",
            'done "replanned"',
        ])
        executor = DryRunExecutor()
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            agent = Agent(Config(dry_run=True, step_pause_s=0), planner,
                          Cap(), executor,
                          audit=AuditLog(Path(tmp) / "a.jsonl"),
                          on_command=events.append)
            result = agent.run("sign me in")
            audit_text = (Path(tmp) / "a.jsonl").read_text()
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps_blocked, 1)
        self.assertEqual(executor.actions, [])   # click after block skipped
        self.assertNotIn("hunter2", audit_text)
        done_ev = [e for e in events if e["verdict"] == "done"][0]
        self.assertIn("command_ready_ms", done_ev["timing"])

    def test_unchanged_frame_not_resent(self):
        class Cap:
            def grab(self):
                return Frame(png_bytes=b"\x07" * 4096, width=1280, height=720)
        planner = FakePlanner(["scroll 100", "scroll 100", "scroll 100",
                               'done "ok"'])
        with tempfile.TemporaryDirectory() as tmp:
            agent = Agent(Config(dry_run=True, step_pause_s=0, max_steps=10),
                          planner, Cap(), DryRunExecutor(),
                          audit=AuditLog(Path(tmp) / "a.jsonl"))
            result = agent.run("keep scrolling the results list")
        self.assertEqual(result.status, "done")
        sent = [c[1] for c in planner.calls]
        self.assertEqual(sent, [True, False, False, True])


if __name__ == "__main__":
    unittest.main()
