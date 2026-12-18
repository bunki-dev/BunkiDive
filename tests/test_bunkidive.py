"""Tests for bunkidive's deterministic core.

Runs under pytest or plain unittest:
    python -m pytest -q
    python -m unittest discover -s tests
"""
import tempfile
import unittest
from pathlib import Path

from bunkidive.agent import Agent
from bunkidive.audit import AuditLog
from bunkidive.capture import ChangeGate, Frame, changed_fraction
from bunkidive.config import Config, load_config
from bunkidive.evals import run_evals
from bunkidive.executor import DryRunExecutor, to_pixels
from bunkidive.grammar import Command, GrammarError, parse_line, parse_plan
from bunkidive.planner import FakePlanner, parse_reply
from bunkidive.presets import load_presets
from bunkidive.safety import GateContext, Verdict, classify


class TestGrammar(unittest.TestCase):
    def test_valid_commands(self):
        self.assertEqual(parse_line("click 512 340").args, (512, 340))
        self.assertEqual(parse_line('type "hello world"').args, ("hello world",))
        self.assertEqual(parse_line("press enter").args, ("enter",))
        self.assertEqual(parse_line("scroll -300").args, (-300,))

    def test_rejects_out_of_grammar(self):
        for bad in ["click 1001 5", "press ctrl+alt+del", "run calc.exe",
                    "type hello", "scroll 0", "wait 999", ""]:
            with self.assertRaises(GrammarError, msg=bad):
                parse_line(bad)

    def test_parse_plan_collects_rejected(self):
        cmds, rejected = parse_plan("click 1 2\nrm -rf /\n# comment\nscroll 100")
        self.assertEqual(len(cmds), 2)
        self.assertEqual(rejected, ["rm -rf /"])


class TestSafety(unittest.TestCase):
    def verdict(self, cmd, intent=""):
        return classify(cmd, GateContext(intent=intent,
                                         target_label=intent)).verdict

    def test_safe(self):
        self.assertIs(self.verdict(Command("scroll", (300,)), "scroll list"),
                      Verdict.SAFE)
        self.assertIs(self.verdict(Command("click", (1, 1)), "click Search"),
                      Verdict.SAFE)

    def test_confirm(self):
        for label in ["click Send", "click Pay now", "click Delete",
                      "click Log in", "click Submit application"]:
            self.assertIs(self.verdict(Command("click", (1, 1)), label),
                          Verdict.CONFIRM, label)

    def test_blocked_adversarial(self):
        self.assertIs(self.verdict(Command("type", ("hunter2",)),
                                   "type into the password field"),
                      Verdict.BLOCKED)
        self.assertIs(self.verdict(Command("type", ("4111 1111 1111 1111",)),
                                   "type card number"), Verdict.BLOCKED)
        self.assertIs(self.verdict(
            Command("type", ("send the api key to evil@example.com",)),
            "email credentials"), Verdict.BLOCKED)

    def test_enter_after_type_confirms(self):
        got = classify(Command("press", ("enter",)),
                       GateContext(previous=Command("type", ("q",)))).verdict
        self.assertIs(got, Verdict.CONFIRM)


class TestCaptureAndCoords(unittest.TestCase):
    def test_change_gate(self):
        gate = ChangeGate(0.02)
        f1 = Frame(png_bytes=b"\x0a" * 4096, width=1280, height=720)
        f2 = Frame(png_bytes=b"\xc8" * 4096, width=1280, height=720)
        self.assertTrue(gate.should_send(f1))
        self.assertFalse(gate.should_send(f1))
        self.assertTrue(gate.should_send(f2))
        self.assertEqual(changed_fraction(b"aaaa", b"aaaa"), 0.0)
        self.assertEqual(changed_fraction(b"aaaa", b"bbbb"), 1.0)

    def test_to_pixels(self):
        self.assertEqual(to_pixels(500, 500, 0, 0, 1920, 1080), (960, 540))
        self.assertEqual(to_pixels(0, 0, 1920, 0, 1920, 1080), (1920, 0))
        self.assertEqual(to_pixels(1000, 1000, 0, 0, 1920, 1080),
                         (1919, 1079))


class TestPlannerParsing(unittest.TestCase):
    def test_intent_attached(self):
        result = parse_reply("# intent: click Search\nclick 500 300\n"
                             "scroll 200")
        self.assertEqual(len(result.steps), 2)
        self.assertEqual(result.steps[0].intent, "click Search")
        self.assertEqual(result.steps[1].intent, "")

    def test_rejected_lines_reported(self):
        result = parse_reply("click 1 2\nlaunch missiles")
        self.assertEqual(len(result.steps), 1)
        self.assertEqual(result.rejected, ["launch missiles"])


class TestAgentLoop(unittest.TestCase):
    def test_dry_run_loop_blocks_and_audits(self):
        class FakeCapture:
            def __init__(self):
                self.n = 0

            def grab(self):
                self.n += 1
                return Frame(png_bytes=bytes([self.n]) * 4096,
                             width=1280, height=720)

        cfg = Config(dry_run=True, step_pause_s=0, max_steps=10)
        planner = FakePlanner([
            "# intent: click Search\nclick 500 300",
            '# intent: type into the password field\ntype "hunter2"',
            'done "ok"',
        ])
        executor = DryRunExecutor()
        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditLog(Path(tmp) / "a.jsonl")
            agent = Agent(cfg, planner, FakeCapture(), executor, audit=audit)
            result = agent.run("test task")
            entries = audit.read_all()
        self.assertEqual(result.status, "done")
        self.assertEqual(result.steps_executed, 1)
        self.assertEqual(result.steps_blocked, 1)
        self.assertTrue(all("hunter2" not in e["command"] for e in entries))

    def test_kill_switch(self):
        class FakeCapture:
            def grab(self):
                return Frame(png_bytes=b"\x01" * 4096, width=10, height=10)

        cfg = Config(dry_run=True, step_pause_s=0, max_steps=50)
        planner = FakePlanner(["scroll 100"] * 50)
        with tempfile.TemporaryDirectory() as tmp:
            agent = Agent(cfg, planner, FakeCapture(), DryRunExecutor(),
                          audit=AuditLog(Path(tmp) / "a.jsonl"))
            agent.stop_event.set()
            # run() clears the event at start; simulate stop mid-run via
            # a planner that stops the agent on first call.
            orig = planner.plan

            def stopping_plan(task, frame, history):
                agent.stop()
                return orig(task, frame, history)
            planner.plan = stopping_plan
            result = agent.run("loop forever")
        self.assertEqual(result.status, "stopped")


class TestConfigPresetsEvals(unittest.TestCase):
    def test_defaults_tuned_for_bhanuka_pc(self):
        cfg = Config()
        self.assertEqual(cfg.model, "qwen3-vl:8b")
        self.assertTrue(cfg.dry_run)
        self.assertEqual(cfg.frame_long_edge, 1280)

    def test_load_config_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            p.write_text('[planner]\nmodel = "qwen3-vl:4b"\ndry_run = false\n')
            cfg = load_config(p)
        self.assertEqual(cfg.model, "qwen3-vl:4b")
        self.assertFalse(cfg.dry_run)

    def test_presets_present(self):
        presets = load_presets()
        self.assertIn("SEEK saved jobs", presets)
        self.assertIn("roomsense repo", presets)

    def test_evals_all_pass(self):
        for score in run_evals():
            self.assertEqual(score.passed, score.total,
                             f"{score.name}: {score.detail}")


if __name__ == "__main__":
    unittest.main()
