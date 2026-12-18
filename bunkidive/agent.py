"""Agent loop: capture -> stream-plan -> safety gate -> execute.

Latency shape: instant commands (scroll/open/press/stop…) skip the
model entirely; everything else streams — each command line is
gated and executed the moment it lands, while the model is still
writing the rest of its reply. Unchanged screens send a short note
instead of resending the same JPEG.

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
from .capture import ChangeGate, Frame, changed_bbox, crop_jpeg_b64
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
    if cmd.verb in ("fill_label", "set_text"):
        if verdict == "blocked":
            return (f'{cmd.verb} "{cmd.args[0]}" '
                    f"<redacted, {len(cmd.args[1])} chars>")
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
                 on_frame: FrameFn | None = None,
                 browser=None, program=None):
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
        self.last_latency: dict = {}
        self.browser = browser
        self.program = program
        self.mode = "screen"           # resolved per run()
        self._semantic_sig = ""
        # Narrate model fallback switches in the conversation.
        if hasattr(planner, "on_switch"):
            planner.on_switch = self._on_model_switch

    def stop(self) -> None:
        self.stop_event.set()

    def _on_model_switch(self, old: str, new: str, reason: str) -> None:
        self.on_command({
            "id": self._next_id(), "ts": time.time(), "role": "agent",
            "narration": (f"That model stalled — switching from {old} "
                          f"to {new} and carrying on."),
            "command": "", "intent": "model fallback",
            "verdict": "ask", "reason": reason, "outcome": "switched model",
            "state": "asked", "dry_run": self.cfg.dry_run,
            "guide": bool(getattr(self.cfg, "guide_mode", False)),
            "target": None, "instant": False,
            "provider": new, "model": getattr(self.planner, "model", ""),
            "mode": self.mode, "timing": {},
        })

    def _next_id(self) -> int:
        self._event_seq += 1
        return self._event_seq

    def _emit(self, event_id: int, planned: PlannedStep | None,
              verdict: str, reason: str, outcome: str, state: str,
              raw_command: str = "", timing: dict | None = None,
              instant: bool = False) -> None:
        cmd = planned.command if planned else None
        intent = planned.intent if planned else ""
        guide = bool(getattr(self.cfg, "guide_mode", False))
        target = None
        if cmd and cmd.verb in ("click", "drag"):
            target = {"x": cmd.args[0], "y": cmd.args[1]}
        elif cmd and cmd.verb in ("click_text", "click_control",
                                  "fill_label", "set_text"):
            el = getattr(self.executor, "last_element", None)
            if el is not None:
                cx, cy = el.centre
                target = {"x": cx, "y": cy, "label": el.label,
                          "rect": list(el.rect)}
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
            "instant": instant,
            "provider": getattr(self.planner, "provider_label", "Local"),
            "model": getattr(self.planner, "model", ""),
            "mode": self.mode,
            "timing": timing or {},
        })

    # -- one command through the gate -----------------------------------
    def _dispatch(self, task: str, planned: PlannedStep, frame,
                  result: RunResult, previous: Command | None,
                  timing: dict, instant: bool = False) -> str:
        """Gate + execute one command. Returns an outcome tag:
        executed|blocked|declined|done|ask|stopped. Sets result
        status/summary for done/ask/stopped."""
        cmd = planned.command
        event_id = self._next_id()
        if cmd.verb == "done":
            self._log(task, planned, "safe", "task complete", frame, "done")
            self._emit(event_id, planned, "done", "task complete",
                       cmd.args[0], "done", timing=timing, instant=instant)
            result.status, result.summary = "done", cmd.args[0]
            return "done"
        if cmd.verb == "ask":
            self._log(task, planned, "safe", "needs human", frame, "asked")
            self._emit(event_id, planned, "ask", "needs human",
                       cmd.args[0], "asked", timing=timing, instant=instant)
            result.status, result.summary = "ask", cmd.args[0]
            return "ask"

        decision = classify(cmd, GateContext(
            intent=planned.intent,
            target_label=(str(cmd.args[0])
                          if cmd.verb in ("click_text", "click_control",
                                          "fill_label", "set_text",
                                          "menu", "close_app")
                          else planned.intent),
            previous=previous,
            allowlist_apps=self.cfg.allowlist_apps,
        ))
        if decision.verdict is Verdict.BLOCKED:
            result.steps_blocked += 1
            self._log(task, planned, "blocked", decision.reason, frame,
                      "not executed")
            self._emit(event_id, planned, "blocked", decision.reason,
                       "not executed", "blocked", timing=timing,
                       instant=instant)
            result.history.append(
                f"BLOCKED {cmd} ({decision.reason}) — choose another way")
            return "blocked"

        if decision.verdict is Verdict.CONFIRM:
            self.status(f"Confirm? {cmd} — {decision.reason}")
            self._emit(event_id, planned, "confirm", decision.reason,
                       "waiting for you…", "pending", timing=timing,
                       instant=instant)
            if not self.confirm(planned, decision.reason):
                result.steps_declined += 1
                self._log(task, planned, "confirm", decision.reason, frame,
                          "declined by human")
                self._emit(event_id, planned, "confirm", decision.reason,
                           "declined by human", "declined", timing=timing,
                           instant=instant)
                result.history.append(
                    f"human declined {cmd} ({decision.reason})")
                return "declined"

        self.status(f"{'[dry-run] ' if self.cfg.dry_run else ''}{cmd}")
        t_exec = time.perf_counter()
        try:
            outcome = self.executor.execute(cmd, frame)
        except Exception as exc:  # noqa: BLE001 - semantic resolution
            from .executor import AmbiguousTarget, TargetNotFound
            if isinstance(exc, (AmbiguousTarget, TargetNotFound)):
                self._log(task, planned, "ask", str(exc), frame, "asked")
                self._emit(event_id, planned, "ask", str(exc), str(exc),
                           "asked", timing=timing, instant=instant)
                result.status, result.summary = "ask", str(exc)
                return "ask"
            if isinstance(exc, ValueError) and "password" in str(exc):
                result.steps_blocked += 1
                self._log(task, planned, "blocked", str(exc), frame,
                          "not executed")
                self._emit(event_id, planned, "blocked", str(exc),
                           "not executed", "blocked", timing=timing,
                           instant=instant)
                result.history.append(f"BLOCKED {cmd} ({exc})")
                return "blocked"
            raise
        timing = {**timing,
                  "execute_ms": round((time.perf_counter() - t_exec) * 1000)}
        timing["total_ms"] = round(
            timing.get("capture_ms", 0) + timing.get("command_ready_ms", 0)
            + timing["execute_ms"])
        self.last_latency = {**timing, "instant": instant,
                             "provider": getattr(
                                 self.planner, "provider_label", "Local")}
        result.steps_executed += 1
        self._log(task, planned, decision.verdict.value, decision.reason,
                  frame, outcome)
        self._emit(event_id, planned, decision.verdict.value,
                   decision.reason, outcome, "executed", timing=timing,
                   instant=instant)
        result.history.append(f"{cmd} -> {outcome}")
        return "executed"

    def _run_instant(self, task: str, match) -> RunResult:
        """Zero-model-call path: same gate, same audit, ~instant."""
        from .grammar import Command as _Cmd
        result = RunResult(status="done", summary=match.summary)
        if match.stop:
            result.status = "stopped"
            return result
        # No screenshot at all: instant verbs (scroll/press/open/wait/
        # type) need no coordinates, so capture would be pure latency.
        frame = None
        capture_ms = 0
        previous = None
        for planned in match.steps:
            timing = {"capture_ms": capture_ms, "first_token_ms": 0,
                      "command_ready_ms": 0}
            outcome = self._dispatch(task, planned, frame, result, previous,
                                     timing, instant=True)
            previous = planned.command
            if outcome == "blocked":
                result.status = "ask"
                result.summary = ("That one's blocked by the safety gate — "
                                  "I won't do it even when asked directly.")
                return result
            if outcome == "declined":
                result.status = "ask"
                result.summary = "OK, I won't do that."
                return result
        return result

    def run(self, task: str) -> RunResult:
        self.stop_event.clear()
        self._gate.reset()
        self.last_latency = {}
        # Instant fast-path: scroll/open/press/wait/stop/type with no
        # model call at all — still through the safety gate.
        from .instant import match_instant
        from .presets import load_presets
        instant = match_instant(task, load_presets())
        if instant is not None:
            return self._run_instant(task, instant)

        # Mode: auto-detect per task; semantic backends only when
        # actually available, vision is always the fallback.
        from .semantic import compact_context, detect_mode
        browser_ok = program_ok = False
        if self.browser is not None:
            try:
                browser_ok = bool(self.browser.health()[0])
            except Exception:  # noqa: BLE001
                browser_ok = False
        if self.program is not None and getattr(
                self.cfg, "program_enabled", True):
            try:
                program_ok = bool(self.program.health()[0])
            except Exception:  # noqa: BLE001
                program_ok = False
        self.mode = detect_mode(
            task, browser_available=browser_ok,
            program_available=program_ok,
            override=getattr(self.cfg, "mode", "auto") or "auto")
        self._semantic_sig = ""

        result = RunResult(status="max_steps")
        previous: Command | None = None
        frame: Frame | None = None
        unchanged_streak = 0

        for step_no in range(self.cfg.max_steps):
            if self.stop_event.is_set():
                result.status = "stopped"
                result.summary = "Stopped by kill switch."
                return result

            t_cap = time.perf_counter()
            grabbed = self.capture.grab()
            capture_ms = round((time.perf_counter() - t_cap) * 1000)
            self.on_frame(grabbed)
            # Change gate: unchanged screen -> don't resend the JPEG;
            # send a short note instead (resend every Nth time so the
            # planner never goes blind for long).
            send_frame = grabbed
            frame_unchanged = False
            if self._gate.should_send(grabbed, force=frame is None):
                if (frame is not None and getattr(self.cfg, "crop_changed",
                                                  False)):
                    bbox = changed_bbox(frame.png_bytes, grabbed.png_bytes)
                    if bbox:
                        grabbed.crop_b64 = crop_jpeg_b64(
                            grabbed.png_bytes, bbox)
                frame = grabbed
                unchanged_streak = 0
            else:
                unchanged_streak += 1
                if unchanged_streak >= max(
                        1, getattr(self.cfg, "unchanged_resend_every", 3)):
                    frame = grabbed
                    unchanged_streak = 0
                else:
                    send_frame = None
                    frame_unchanged = True
                    result.history.append("(screen unchanged)")

            # Semantic context (DOM/UIA elements) for this step.
            context = ""
            semantic_unchanged = False
            backend = (self.browser if self.mode == "browser"
                       else self.program if self.mode == "program"
                       else None)
            if backend is not None:
                try:
                    elements = backend.snapshot()
                    context = compact_context(
                        elements, self.mode,
                        cap=getattr(self.cfg, "semantic_cap", 40))
                    sig = "|".join(
                        f"{e.role}:{e.label}:{e.rect}" for e in elements)
                    semantic_unchanged = bool(
                        sig and sig == self._semantic_sig)
                    self._semantic_sig = sig
                except Exception:  # noqa: BLE001 - vision fallback
                    context = ""
                    self.mode = "screen"
            if semantic_unchanged and frame is not None:
                # DOM/UIA unchanged: skip screenshot encode/upload.
                send_frame = None
                frame_unchanged = True

            self.status(f"Step {step_no + 1}: planning…")
            first_token_ms: float | None = None
            got_step = False
            aborted = False
            try:
                stream = self.planner.plan_stream(
                    task, send_frame, result.history,
                    frame_unchanged=frame_unchanged, context=context,
                    mode=self.mode)
                for event in stream:
                    if self.stop_event.is_set():
                        result.status = "stopped"
                        result.summary = "Stopped by kill switch."
                        stream.close()
                        return result
                    if event.kind == "token":
                        first_token_ms = event.at_ms
                        continue
                    if event.kind == "rejected":
                        self.audit.record(
                            task=task, command=event.rejected, intent="",
                            verdict="rejected-grammar",
                            reason="outside command grammar",
                            frame_sha256=frame.sha256 if frame else "",
                            dry_run=self.cfg.dry_run,
                            outcome="not executed")
                        result.history.append(
                            f"rejected (grammar): {event.rejected}")
                        self._emit(self._next_id(), None, "rejected",
                                   "outside command grammar", "not executed",
                                   "rejected", raw_command=event.rejected)
                        continue
                    planned = event.step
                    if planned is None:
                        continue
                    got_step = True
                    timing = {
                        "capture_ms": capture_ms,
                        "first_token_ms": (round(first_token_ms)
                                           if first_token_ms is not None
                                           else None),
                        "command_ready_ms": round(event.at_ms),
                        "frame_kib": (round(len(send_frame.image_bytes)
                                            / 1024)
                                      if send_frame else 0),
                        "frame_unchanged": frame_unchanged,
                    }
                    outcome = self._dispatch(
                        task, planned, frame, result, previous, timing)
                    previous = planned.command
                    if outcome in ("done", "ask"):
                        stream.close()
                        return result
                    if outcome == "blocked":
                        # Abort the rest of this reply; replan with the
                        # block in history instead of executing a plan
                        # that assumed the blocked step happened.
                        stream.close()
                        aborted = True
                        break
                    if outcome == "executed" and self.cfg.step_pause_s:
                        time.sleep(self.cfg.step_pause_s)
            except RuntimeError as exc:
                result.status = "error"
                result.summary = str(exc)
                return result

            if not got_step and not aborted:
                result.history.append("(planner returned no valid commands)")

        result.summary = f"Reached max_steps={self.cfg.max_steps}."
        return result

    def _log(self, task, planned: PlannedStep, verdict: str, reason: str,
             frame: Frame | None, outcome: str) -> None:
        cmd = planned.command
        # Never write typed text to the audit log — length only.
        if cmd.verb == "type":
            shown = f'type <{len(cmd.args[0])} chars>'
        elif cmd.verb in ("fill_label", "set_text"):
            shown = (f'{cmd.verb} "{cmd.args[0]}" '
                     f'<{len(cmd.args[1])} chars>')
        else:
            shown = str(cmd)
        self.audit.record(
            task=task, command=shown, intent=planned.intent,
            verdict=verdict, reason=reason,
            frame_sha256=frame.sha256 if frame else "",
            dry_run=self.cfg.dry_run, outcome=outcome,
        )
