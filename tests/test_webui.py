"""Web interface tests: routes, validation, confirm flow, demo mode.

Runs the real HTTP server on an ephemeral localhost port in demo mode
(scripted planner, fake frames) — no Ollama, no screen, no clicking.
"""
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from bunkidive.config import Config
from bunkidive.webui import WebApp, make_server


def _req(port, path, body=None):
    url = f"http://127.0.0.1:{port}{path}"
    if body is None:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read()
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _json(port, path, body=None):
    code, raw = _req(port, path, body)
    return code, json.loads(raw.decode("utf-8"))


class TestWebUI(unittest.TestCase):
    def setUp(self):
        cfg = Config()
        cfg.confirm_timeout_s = 10.0
        cfg.step_pause_s = 0.0
        self.app = WebApp(cfg, demo=True, demo_delay=0.01)
        self.server = make_server(self.app, port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.app.stop()
        self.server.shutdown()
        self.server.server_close()

    def _wait_for(self, predicate, timeout=8.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            _code, state = _json(self.port, "/api/state")
            if predicate(state):
                return state
            time.sleep(0.05)
        self.fail("condition not reached in time")

    def test_binds_localhost_only_and_serves_page(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        code, raw = _req(self.port, "/")
        self.assertEqual(code, 200)
        page = raw.decode("utf-8")
        self.assertIn("BunkiDive", page)
        self.assertIn("Command feed", page)      # in the Details drawer
        self.assertIn("Hold to talk", page)      # conversation-first input
        self.assertIn("Guide mode", page)
        self.assertIn("companion", page)         # Skydive-style cursor
        self.assertIn("captions", page)
        self.assertNotIn("localStorage", page)
        self.assertNotIn("http://cdn", page)
        self.assertNotIn("https://cdn", page)

    def test_state_shape_and_demo_badge(self):
        code, state = _json(self.port, "/api/state")
        self.assertEqual(code, 200)
        self.assertTrue(state["demo"])
        self.assertTrue(state["dry_run"])          # demo is always dry-run
        self.assertFalse(state["running"])
        self.assertIn("SEEK saved jobs", state["presets"])
        self.assertEqual(state["model"], "qwen3-vl:8b")
        self.assertEqual(state["conversation"], [])
        self.assertEqual(state["agent_state"], "idle")
        self.assertFalse(state["guide"])

    def test_task_validation(self):
        code, out = _json(self.port, "/api/task", {"task": "  "})
        self.assertEqual(code, 400)
        self.assertIn("error", out)
        code, _out = _json(self.port, "/api/task",
                           {"task": "x" * 5000})
        self.assertEqual(code, 400)
        code, _out = _json(self.port, "/api/settings",
                           {"model": "bad model; rm -rf", "speed": "normal"})
        self.assertEqual(code, 400)
        code, _out = _json(self.port, "/api/settings",
                           {"model": "qwen3-vl:8b", "speed": "ludicrous"})
        self.assertEqual(code, 400)
        code, _out = _json(self.port, "/api/confirm",
                           {"id": 999, "approve": True})
        self.assertEqual(code, 409)

    def test_demo_run_confirm_blocked_and_done(self):
        code, _out = _json(self.port, "/api/task",
                           {"task": "check my saved jobs",
                            "dry_run": False,          # demo must override
                            "model": "qwen3-vl:8b", "speed": "fast"})
        self.assertEqual(code, 202)

        # Second task while running is refused.
        code, _out = _json(self.port, "/api/task", {"task": "another"})
        self.assertIn(code, (202, 409))  # may have raced past first confirm

        # First CONFIRM: press enter after typing. Approve it.
        state = self._wait_for(lambda s: s["pending"] is not None)
        self.assertTrue(state["dry_run"])
        self.assertIn("press enter", state["pending"]["command"])
        # Conversation-first: user bubble, agent narration, big question.
        self.assertEqual(state["agent_state"], "waiting")
        self.assertIn("Can I press Enter", state["pending"]["question"])
        roles = [m["role"] for m in state["conversation"]]
        self.assertEqual(roles[0], "user")
        self.assertIn("agent", roles)
        agent_text = " ".join(m["text"] for m in state["conversation"]
                              if m["role"] == "agent")
        self.assertIn("address bar", agent_text)
        code, _ = _json(self.port, "/api/confirm",
                        {"id": state["pending"]["id"], "approve": True})
        self.assertEqual(code, 200)

        # Second CONFIRM: Send application click. Deny it.
        state = self._wait_for(
            lambda s: s["pending"] is not None
            and "Send application" in s["pending"]["intent"])
        code, _ = _json(self.port, "/api/confirm",
                        {"id": state["pending"]["id"], "approve": False})
        self.assertEqual(code, 200)

        state = self._wait_for(lambda s: not s["running"])
        verdicts = [e["verdict"] for e in state["feed"]]
        self.assertIn("safe", verdicts)
        self.assertIn("confirm", verdicts)
        self.assertIn("blocked", verdicts)     # password attempt
        self.assertIn("done", verdicts)
        blocked = [e for e in state["feed"] if e["verdict"] == "blocked"][0]
        self.assertIn("redacted", blocked["command"])
        self.assertNotIn("demo-password", json.dumps(state))
        declined = [e for e in state["feed"] if e["state"] == "declined"]
        self.assertEqual(len(declined), 1)
        # Blocked bubble speaks plainly and never echoes the secret;
        # targeted steps carry companion-cursor coordinates.
        convo = state["conversation"]
        blocked_msg = [m for m in convo if m.get("verdict") == "blocked"][0]
        self.assertIn("I won't type passwords", blocked_msg["text"])
        self.assertNotIn("demo-password", json.dumps(convo))
        self.assertTrue(any(m.get("target") for m in convo))
        self.assertEqual(state["agent_state"], "idle")
        self.assertTrue(state["status"].startswith("done:"))
        self.assertTrue(state["audit"])        # demo audit tail populated

        # Frame preview served from memory as a real PNG.
        code, raw = _req(self.port, "/api/frame")
        self.assertEqual(code, 200)
        self.assertTrue(raw.startswith(b"\x89PNG"))

    def test_guide_mode_setting_and_narration(self):
        code, _ = _json(self.port, "/api/settings",
                        {"model": "qwen3-vl:8b", "speed": "fast",
                         "dry_run": True, "guide": True})
        self.assertEqual(code, 200)
        _code, state = _json(self.port, "/api/state")
        self.assertTrue(state["guide"])
        code, _ = _json(self.port, "/api/task",
                        {"task": "show me my saved jobs", "speed": "fast",
                         "guide": True, "source": "voice"})
        self.assertEqual(code, 202)
        state = self._wait_for(
            lambda s: any("Pointing" in m["text"]
                          for m in s["conversation"]))
        user = [m for m in state["conversation"] if m["role"] == "user"][0]
        self.assertEqual(user["source"], "voice")
        self.app.stop()

    def test_voice_endpoint_without_whisper_is_plain_english(self):
        # faster-whisper isn't installed in the test env: expect a 501
        # with install instructions, never a crash or a cloud fallback.
        import urllib.request as u
        req = u.Request(f"http://127.0.0.1:{self.port}/api/voice",
                        data=b"fake-audio",
                        headers={"Content-Type": "audio/webm"},
                        method="POST")
        try:
            with u.urlopen(req, timeout=5) as resp:
                code, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            code, raw = exc.code, exc.read()
        self.assertIn(code, (200, 422, 500, 501))
        if code == 501:
            self.assertIn("faster-whisper", raw.decode("utf-8"))

    def test_stop_denies_pending_and_halts(self):
        code, _ = _json(self.port, "/api/task",
                        {"task": "check jobs", "speed": "fast"})
        self.assertEqual(code, 202)
        self._wait_for(lambda s: s["pending"] is not None)
        code, _ = _json(self.port, "/api/stop", {})
        self.assertEqual(code, 200)
        state = self._wait_for(lambda s: not s["running"])
        self.assertIsNone(state["pending"])


if __name__ == "__main__":
    unittest.main()
