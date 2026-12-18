"""Agent loop: capture -> plan -> safety gate -> execute -> repeat.

The loop is UI-agnostic: confirmation and status go through callbacks,
so the Tkinter overlay, the CLI, and the eval harness all drive the
same code. Kill switch: a threading.Event the UI / hotkey listener sets;
checked before every command, so STOP actually stops.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .audit import AuditLog
from .capture import ChangeGate, Frame
from .config import Config
from .grammar import Command
from .narration import narrate
from .planner import PlannedStep
from .safety import GateContext, Verdict, classify

# confirm(step, reason) -> True to proceed. Default: refuse.
ConfirmFn = Callable[[PlannedStep, str], bool]
StatusFn = Callable[[str], None]
# on_command(event dict) — live conversation/feed events for interfaces.
# Event keys: id, ts, role ("agent"), narration (plain-English spoken
# line — the conversation text), command (display-safe), intent,
# verdict (safe|confirm|blocked|rejected|done|ask), reason, outcome,
# state (pending|executed|declined|blocked|rejected|done|asked),
# dry_run, guide, target ({x, y} normalised 0-1000 for click/drag,
# else None — lets the interface fly its companion cursor there)
CommandFn = Callable[[dict], None]
# on_frame(frame) — latest captured frame, for a preview pane. The frame
# is served from memory by the UI; it is never written to disk.
FrameFn = Callable[[Frame], None]


def display_command(cmd: Command, verdict: str = "") -> str:
    """Command text safe to show in a UI feed.

    Typed text is shown (it is on the user's own screen anyway) except
    when the gate blocked it as a credential/payment attempt — then it
    is redacted, same principle as the audit log.
    """
    if cmd.verb == "type" and verdict == "blocked":
        return f"type <redacted, {len(cmd.args[0])} chars>"
    shown = str(cmd)
    return shown if len(shown) <= 140 else shown[:137] + "…"


@dataclass
class RunResult:
    status: str            # done | ask | stopped | max_steps | error
    summary: str = ""
    steps_executed: int = 0
    steps_blocked: int = 0
    steps_declined: int = 0
    history: list[str] = field(default_factory=list)


class Agent:
    def __init__(self, config: Config, planner, capture, executor,
                 audit: AuditLog | None = None,
                 confirm: ConfirmFn | None = None,
                 status: StatusFn | None = None,
                 on_command: CommandFn | None = None,
                 on_frame: FrameFn | None = None):
        self.cfg = config
        self.planner = planner
        self.capture = capture          # object with .grab() -> Frame
        self.executor = executor        # object with .execute(cmd, frame)
        self.audit = audit or AuditLog(config.audit_path)
        self.confirm = confirm or (lambda step, reason: False)
        self.status = status or (lambda msg: None)
        self.on_command = on_command or (lambda event: None)
        self.on_frame = on_frame or (lambda frame: None)
        self.stop_event = threading.Event()
        self._gate = ChangeGate(config.change_threshold)
        self._event_seq = 0

    def stop(self) -> None:
        self.stop_event.set()

    def _next_id(self) -> int:
        self._event_seq += 1
        return self._event_seq

    def _emit(self, event_id: int, planned: PlannedStep | None,
              verdict: str, reason: str, outcome: str, state: str,
              raw_command: str = "") -> None:
        cmd = planned.command if planned else None
        intent = planned.intent if planned else ""
        guide = bool(getattr(self.cfg, "guide_mode", False))
        target = None
        if cmd and cmd.verb in ("click", "drag"):
            target = {"x": cmd.args[0], "y": cmd.args[1]}
        self.on_command({
            "id": event_id,
            "ts": time.time(),
            "role": "agent",
            "narration": narrate(cmd, intent, verdict, reason, state,
                                 outcome, guide=guide),
            "command": (display_command(cmd, verdict) if cmd
                        else raw_command[:140]),
            "intent": intent,
            "verdict": verdict,
            "reason": reason,
            "outcome": outcome,
            "state": state,
            "dry_run": self.cfg.dry_run,
            "guide": guide,
            "target": target,
        })

    def run(self, task: str) -> RunResult:
        self.stop_event.clear()
        self._gate.reset()
        result = RunResult(status="max_steps")
        previous: Command | None = None
        frame: Frame | None = None

        for step_no in range(self.cfg.max_steps):
            if self.stop_event.is_set():
                result.status = "stopped"
                result.summary = "Stopped by kill switch."
                return result

            grabbed = self.capture.grab()
            self.on_frame(grabbed)
            # Change gate: unchanged screen -> reuse last frame, tell the
            # planner nothing moved (history note) instead of resending.
            if self._gate.should_send(grabbed, force=frame is None):
                frame = grabbed
            else:
                result.history.append("(screen unchanged)")

            self.status(f"Step {step_no + 1}: planning…")
            try:
                plan = self.planner.plan(task, frame, result.history)
            except RuntimeError as exc:
                result.status = "error"
                result.summary = str(exc)
                return result

            for bad in plan.rejected:
                self.audit.record(
                    task=task, command=bad, intent="",
                    verdict="rejected-grammar",
                    reason="outside command grammar",
                    frame_sha256=frame.sha256 if frame else "",
                    dry_run=self.cfg.dry_run, outcome="not executed",
                )
                result.history.append(f"rejected (grammar): {bad}")
                self._emit(self._next_id(), None, "rejected",
                           "outside command grammar", "not executed",
                           "rejected", raw_command=bad)

            if not plan.steps:
                result.history.append("(planner returned no valid commands)")
                continue

            for planned in plan.steps:
                if self.stop_event.is_set():
                    result.status = "stopped"
                    result.summary = "Stopped by kill switch."
                    return result
                cmd = planned.command
                event_id = self._next_id()

                if cmd.verb == "done":
                    self._log(task, planned, "safe", "task complete", frame,
                              "done")
                    self._emit(event_id, planned, "done", "task complete",
                               cmd.args[0], "done")
                    result.status = "done"
                    result.summary = cmd.args[0]
                    return result
                if cmd.verb == "ask":
                    self._log(task, planned, "safe", "needs human", frame,
                              "asked")
                    self._emit(event_id, planned, "ask", "needs human",
                               cmd.args[0], "asked")
                    result.status = "ask"
                    result.summary = cmd.args[0]
                    return result

                decision = classify(cmd, GateContext(
                    intent=planned.intent,
                    target_label=planned.intent,
                    previous=previous,
                    allowlist_apps=self.cfg.allowlist_apps,
                ))

                if decision.verdict is Verdict.BLOCKED:
                    result.steps_blocked += 1
                    self._log(task, planned, "blocked", decision.reason,
                              frame, "not executed")
                    self._emit(event_id, planned, "blocked",
                               decision.reason, "not executed", "blocked")
                    result.history.append(
                        f"BLOCKED {cmd} ({decision.reason}) — choose another way")
                    previous = cmd
                    continue

                if decision.verdict is Verdict.CONFIRM:
                    self.status(f"Confirm? {cmd} — {decision.reason}")
                    self._emit(event_id, planned, "confirm",
                               decision.reason, "waiting for you…",
                               "pending")
                    if not self.confirm(planned, decision.reason):
                        result.steps_declined += 1
                        self._log(task, planned, "confirm", decision.reason,
                                  frame, "declined by human")
                        self._emit(event_id, planned, "confirm",
                                   decision.reason, "declined by human",
                                   "declined")
                        result.history.append(
                            f"human declined {cmd} ({decision.reason})")
                        previous = cmd
                        continue

                self.status(f"{'[dry-run] ' if self.cfg.dry_run else ''}{cmd}")
                outcome = self.executor.execute(cmd, frame)
                result.steps_executed += 1
                self._log(task, planned, decision.verdict.value,
                          decision.reason, frame, outcome)
                self._emit(event_id, planned, decision.verdict.value,
                           decision.reason, outcome, "executed")
                result.history.append(f"{cmd} -> {outcome}")
                previous = cmd
                if self.cfg.step_pause_s:
                    time.sleep(self.cfg.step_pause_s)

        result.summary = f"Reached max_steps={self.cfg.max_steps}."
        return result

    def _log(self, task, planned: PlannedStep, verdict: str, reason: str,
             frame: Frame | None, outcome: str) -> None:
        cmd = planned.command
        # Never write typed text to the audit log — length only.
        shown = (f'type <{len(cmd.args[0])} chars>'
                 if cmd.verb == "type" else str(cmd))
        self.audit.record(
            task=task, command=shown, intent=planned.intent,
            verdict=verdict, reason=reason,
            frame_sha256=frame.sha256 if frame else "",
            dry_run=self.cfg.dry_run, outcome=outcome,
        )
