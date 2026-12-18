"""Capability pass: all models + browser use + program use.

Mocked CDP/UIA trees only — no Chrome, no Windows, no network.
"""
import tempfile
import unittest
from pathlib import Path

from bunkidive.agent import Agent
from bunkidive.audit import AuditLog
from bunkidive.browser import BrowserBackend, MockBrowserBackend
from bunkidive.config import Config
from bunkidive.evals import _FakeCapture
from bunkidive.executor import (AmbiguousTarget, DryRunExecutor,
                                ModeExecutor, TargetNotFound)
from bunkidive.grammar import Command, GrammarError, parse_line
from bunkidive.grounding import GroundingError, normalise_line
from bunkidive.instant import match_instant
from bunkidive.models import (matrix_for_ui, parse_fallback_chain,
                              probe_verdict, profile_for)
from bunkidive.planner import FakePlanner, FallbackPlanner, StreamParser
from bunkidive.program import MockProgramBackend
from bunkidive.safety import GateContext, Verdict, classify
from bunkidive.semantic import Element, compact_context, detect_mode, resolve


def browser_elements():
    return [
        Element("b1", "browser", "link", "Saved jobs", "",
                (80, 180, 260, 220), {"tag": "a"}),
        Element("b2", "browser", "button", "Apply", "",
                (700, 560, 880, 620), {"tag": "button"}),
        Element("b3", "browser", "textbox", "Email", "",
                (300, 300, 700, 350), {"tag": "input", "type": "email"}),
        Element("b4", "browser", "textbox", "Password", "",
                (300, 380, 700, 430),
                {"tag": "input", "type": "password", "value": "hunter2"}),
    ]


def program_windows():
    return {"Excel": [
        Element("p1", "program", "button", "Save", "",
                (60, 60, 140, 100), {"window": "Excel"}),
        Element("p2", "program", "textbox", "Name Box", "",
                (60, 140, 240, 180), {"window": "Excel"}),
        Element("p3", "program", "textbox", "Password", "",
                (60, 200, 240, 240),
                {"window": "Excel", "is_password": True}),
    ]}


class TestGrammarSemantic(unittest.TestCase):
    def test_semantic_verbs_parse(self):
        self.assertEqual(parse_line('click_text "Apply"').args, ("Apply",))
        self.assertEqual(parse_line('fill_label "Email" "a@b.c"').args,
                         ("Email", "a@b.c"))
        self.assertEqual(parse_line('menu "File > Save"').verb, "menu")
        self.assertEqual(parse_line("tab_new").verb, "tab_new")
        self.assertEqual(parse_line('shortcut "ctrl+s"').args, ("ctrl+s",))

    def test_dangerous_forms_rejected(self):
        for line in ('goto "file:///etc/passwd"',
                     'goto "javascript:alert(1)"',
                     'shortcut "win+r"', 'shortcut "ctrl+alt+del"',
                     'fill_label Email a@b.c', 'click_text Apply'):
            with self.assertRaises(GrammarError, msg=line):
                parse_line(line)


class TestGroundingModels(unittest.TestCase):
    def test_dialects(self):
        self.assertEqual(normalise_line("click 0.512 0.34"), "click 512 340")
        self.assertEqual(normalise_line("click [512, 340]"), "click 512 340")
        self.assertEqual(
            normalise_line("click 983 367", 1920, 1080, "pixels"),
            "click 512 340")
        with self.assertRaises(GroundingError):
            normalise_line("click 2000 5")

    def test_stream_parser_dialect(self):
        parser = StreamParser(1920, 1080, "pixels")
        events = parser.feed("click 960 540\n")
        steps = [e for e in events if e.kind == "step"]
        self.assertEqual(steps[0].step.command.args, (500, 500))

    def test_profiles_and_chain(self):
        self.assertEqual(profile_for("local", "qwen3-vl:8b-instruct-q4")
                         .frame_long_edge, 1280)
        self.assertEqual(profile_for("local", "unknown-model").coord_format,
                         "norm1000")
        self.assertGreaterEqual(len(matrix_for_ui()), 11)
        self.assertEqual(
            parse_fallback_chain("openai:gpt-5-mini, local"),
            [("openai", "gpt-5-mini"), ("local", "")])

    def test_probe_verdicts(self):
        self.assertFalse(probe_verdict(
            "local", "qwen3-vl:8b", reachable=False, model_present=None,
            latency_ms=None, vision=True)["ok"])
        v = probe_verdict("local", "qwen3-vl:8b", reachable=True,
                          model_present=False, latency_ms=10, vision=True)
        self.assertIn("ollama pull", v["verdict"])
        self.assertTrue(probe_verdict(
            "local", "qwen3-vl:8b", reachable=True, model_present=True,
            latency_ms=200, vision=True)["ok"])


class TestSemantic(unittest.TestCase):
    def test_resolve(self):
        els = browser_elements()
        self.assertEqual(resolve(els, "Saved jobs").status, "exact")
        self.assertIsNotNone(resolve(els, "saved job").element)
        self.assertEqual(resolve(els, "Nope").status, "none")
        dup = [Element("a", "browser", "button", "Delete", "",
                       (0, 0, 100, 50), {}),
               Element("b", "browser", "button", "Delete", "",
                       (0, 100, 100, 150), {})]
        self.assertEqual(resolve(dup, "Delete").status, "ambiguous")

    def test_context_redacts_password(self):
        ctx = compact_context(browser_elements(), "browser")
        self.assertNotIn("hunter2", ctx)
        self.assertIn("Saved jobs", ctx)

    def test_detect_mode(self):
        self.assertEqual(detect_mode("open SEEK", browser_available=True),
                         "browser")
        self.assertEqual(detect_mode("save Excel", program_available=True),
                         "program")
        self.assertEqual(detect_mode("open SEEK"), "screen")
        self.assertEqual(detect_mode("x", override="browser"), "browser")


class TestBackendsMocked(unittest.TestCase):
    def test_mock_browser_password_refused(self):
        b = MockBrowserBackend(browser_elements())
        pw = [e for e in b.snapshot() if e.label == "Password"][0]
        with self.assertRaises(ValueError):
            b.fill(pw, "hunter2")

    def test_cdp_backend_with_fake_transport(self):
        calls = []

        def transport(method, params):
            calls.append((method, params))
            if method == "Runtime.evaluate":
                expr = params.get("expression", "")
                if "querySelectorAll" in expr or "bd" in expr:
                    return {"result": {"value": [
                        {"id": "x1", "role": "button", "name": "Apply",
                         "text": "Apply", "rect": [700, 560, 880, 620],
                         "attrs": {"tag": "button"}}]}}
                return {"result": {"value": "ok"}}
            return {}

        backend = BrowserBackend(transport=transport)
        els = backend.snapshot()
        self.assertEqual(len(els), 1)
        self.assertEqual(els[0].label, "Apply")
        backend.click(els[0])
        self.assertTrue(calls)

    def test_mock_program_shortcut_allowlist(self):
        pr = MockProgramBackend(program_windows())
        self.assertIn("ctrl+s", pr.shortcut("ctrl+s"))
        with self.assertRaises(ValueError):
            pr.shortcut("win+r")


class TestModeExecutor(unittest.TestCase):
    def setUp(self):
        self.browser = MockBrowserBackend(browser_elements())
        self.program = MockProgramBackend(program_windows())
        self.ex = ModeExecutor(DryRunExecutor(), self.browser,
                               self.program, dry_run=False)

    def test_click_text_resolves(self):
        out = self.ex.execute(Command("click_text", ("Saved jobs",)))
        self.assertIn("Saved jobs", out)
        self.assertEqual(self.ex.last_element.label, "Saved jobs")

    def test_fill_password_refused(self):
        with self.assertRaises(ValueError):
            self.ex.execute(Command("fill_label", ("Password", "x")))

    def test_ambiguous_and_missing(self):
        dup = MockBrowserBackend([
            Element("a", "browser", "button", "Delete", "",
                    (0, 0, 100, 50), {}),
            Element("b", "browser", "button", "Delete", "",
                    (0, 100, 100, 150), {})])
        ex = ModeExecutor(DryRunExecutor(), dup, None, dry_run=False)
        with self.assertRaises(AmbiguousTarget):
            ex.execute(Command("click_text", ("Delete",)))
        with self.assertRaises(TargetNotFound):
            self.ex.execute(Command("click_text", ("Missing",)))

    def test_program_verbs(self):
        self.assertIn("Save", self.ex.execute(
            Command("click_control", ("Save",))))
        self.assertIn("Excel", self.ex.execute(
            Command("focus_window", ("Excel",))))


class TestSafetySemantic(unittest.TestCase):
    def verdict(self, cmd):
        return classify(cmd, GateContext(
            intent=str(cmd),
            target_label=str(cmd.args[0]) if cmd.args else "")).verdict

    def test_adversarial(self):
        self.assertIs(self.verdict(
            Command("fill_label", ("Password", "x"))), Verdict.BLOCKED)
        self.assertIs(self.verdict(
            Command("set_text", ("Card number", "4111"))), Verdict.BLOCKED)
        self.assertIs(self.verdict(
            Command("click_text", ("Pay now",))), Verdict.CONFIRM)
        self.assertIs(self.verdict(
            Command("close_app", ("Excel",))), Verdict.CONFIRM)


class TestFallback(unittest.TestCase):
    def test_switch_on_error_and_gibberish(self):
        class Boom(FakePlanner):
            provider_label = "Boom"
            model = "bad"

            def plan_stream(self, *a, **kw):
                raise RuntimeError("stalled")
                yield

        switches = []
        chain = FallbackPlanner(
            [Boom([]), FakePlanner(["run calc.exe\nshell rm -rf /"]),
             FakePlanner(['done "recovered"'])])
        chain.on_switch = lambda o, n, w: switches.append((o, n))
        events = list(chain.plan_stream("t", None, []))
        self.assertEqual(len(switches), 2)
        self.assertEqual(
            [e.step.command.verb for e in events if e.kind == "step"],
            ["done"])


class TestInstantBrowser(unittest.TestCase):
    def test_instant_shapes(self):
        for text, verb in [("open new tab", "tab_new"),
                           ("close tab", "tab_close"),
                           ("go back", "tab_back"),
                           ("search for AI jobs", "goto"),
                           ("go to seek.com.au", "goto")]:
            m = match_instant(text)
            self.assertIsNotNone(m, text)
            self.assertEqual(m.steps[0].command.verb, verb, text)


class TestAgentSemanticLoop(unittest.TestCase):
    def test_browser_mode_loop(self):
        cfg = Config(dry_run=True, step_pause_s=0, max_steps=5,
                     mode="browser")
        planner = FakePlanner([
            '# intent: open saved jobs\nclick_text "Saved jobs"',
            '# intent: fill password\nfill_label "Password" "hunter2"',
            'done "listed saved jobs"',
        ])
        browser = MockBrowserBackend(browser_elements())
        executor = ModeExecutor(DryRunExecutor(), browser, None,
                                dry_run=True)
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditLog(Path(tmp) / "audit.jsonl")
            agent = Agent(cfg, planner, _FakeCapture(), executor,
                          audit=audit, confirm=lambda s, r: False,
                          on_command=events.append, browser=browser)
            result = agent.run("open SEEK saved jobs")
            entries = audit.read_all()
        self.assertEqual(result.status, "done")
        self.assertEqual(agent.mode, "browser")
        self.assertEqual(result.steps_blocked, 1)
        self.assertIn("Saved jobs", planner.last_context)
        self.assertNotIn("hunter2", planner.last_context)
        self.assertTrue(all("hunter2" not in e["command"]
                            for e in entries))
        self.assertTrue(any(e.get("mode") == "browser" for e in events))
        self.assertTrue(any(e.get("target", {}) and
                            e["target"].get("rect") for e in events))


if __name__ == "__main__":
    unittest.main()
