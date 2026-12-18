"""Narration templates: every command/gate combo speaks plainly."""
import unittest

from bunkidive.grammar import parse_line
from bunkidive.narration import blocked_line, confirm_question, narrate


class TestNarration(unittest.TestCase):
    def test_click_uses_intent_target(self):
        cmd = parse_line("click 388 420")
        self.assertEqual(
            narrate(cmd, "open saved jobs / shortlist", "safe",
                    "ordinary click", "executed"),
            "Clicking saved jobs / shortlist…")

    def test_click_no_intent(self):
        self.assertEqual(narrate(parse_line("click 1 2")), "Clicking there…")

    def test_guide_click_points_never_clicks(self):
        line = narrate(parse_line("click 640 512"),
                       "click the Send application button", "safe",
                       "ordinary click", "executed", guide=True)
        self.assertIn("Pointing at", line)
        self.assertIn("not clicking", line)

    def test_type_echoes_short_text(self):
        line = narrate(parse_line('type "au.seek.com"'),
                       "type the SEEK site name")
        self.assertEqual(line, 'Typing "au.seek.com"…')

    def test_press_scroll_wait_drag(self):
        self.assertEqual(narrate(parse_line("press enter")), "Pressing Enter…")
        self.assertIn("Scrolling down", narrate(parse_line("scroll 300")))
        self.assertIn("Scrolling up", narrate(parse_line("scroll -300")))
        self.assertIn("Waiting", narrate(parse_line("wait 2")))
        self.assertIn("Dragging", narrate(parse_line("drag 1 2 3 4")))

    def test_confirm_pending_asks_big_question(self):
        cmd = parse_line("click 640 512")
        line = narrate(cmd, "click the Send application button", "confirm",
                       "click target implies a consequential action",
                       "pending")
        self.assertTrue(line.startswith("I need your OK first."))
        self.assertIn("Can I click the Send application button?", line)
        self.assertEqual(
            confirm_question(cmd, "click the Send application button", ""),
            "Can I click the Send application button?")

    def test_confirm_enter_question(self):
        self.assertEqual(
            confirm_question(parse_line("press enter"), "go to the site", ""),
            "Can I press Enter and submit that?")

    def test_confirm_declined(self):
        line = narrate(parse_line("click 1 2"), "click Send", "confirm",
                       "reason", "declined")
        self.assertIn("won't do that", line)

    def test_blocked_password_never_echoes_secret(self):
        cmd = parse_line('type "demo-password-123"')
        line = narrate(cmd, "type the account password to sign in",
                       "blocked",
                       "typing into a credential field — bunkidive never "
                       "types credentials", "blocked")
        self.assertIn("I won't type passwords", line)
        self.assertNotIn("demo-password", line)

    def test_blocked_variants(self):
        cmd = parse_line('type "x"')
        self.assertIn("card numbers",
                      blocked_line(cmd, "", "typing a card-like number"))
        self.assertIn("shell commands",
                      blocked_line(cmd, "", "typing a shell command"))
        self.assertIn("blocked", blocked_line(cmd, "", "unrecognised verb"))

    def test_done_and_ask_speak_summary(self):
        self.assertEqual(
            narrate(parse_line('done "3 roles found"'), "", "done",
                    "task complete", "done"),
            "3 roles found.")
        self.assertEqual(
            narrate(parse_line('ask "Which job?"'), "", "ask",
                    "needs human", "asked"),
            "Which job?")

    def test_rejected(self):
        self.assertIn("ignored it",
                      narrate(None, "", "rejected",
                              "outside command grammar", "rejected"))


if __name__ == "__main__":
    unittest.main()
