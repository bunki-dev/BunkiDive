"""Tkinter overlay: task box, presets, status, dry-run toggle, STOP.

Thin by design — all logic lives in agent.py. The agent runs on a worker
thread; confirmation prompts are marshalled back to the UI thread.
Kill switch: STOP button, Esc twice, or Ctrl+Alt+Q (global, via pynput
when installed).
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .agent import Agent
from .config import Config, load_config
from .executor import DryRunExecutor, PyAutoGuiExecutor
from .planner import OllamaPlanner, PlannedStep
from .presets import load_presets


class BunkiDiveUI:
    def __init__(self, config: Config | None = None):
        self.cfg = config or load_config()
        self.agent: Agent | None = None
        self._esc_count = 0

        self.root = tk.Tk()
        self.root.title("bunkidive — local screen agent")
        self.root.attributes("-topmost", True)
        self.root.geometry("520x300")
        self._build()
        self._bind_kill_switch()

    def _build(self) -> None:
        pad = {"padx": 10, "pady": 6}
        ttk.Label(self.root, text="What should I do?").pack(anchor="w", **pad)
        self.task_var = tk.StringVar()
        entry = ttk.Entry(self.root, textvariable=self.task_var)
        entry.pack(fill="x", **pad)
        entry.bind("<Return>", lambda _e: self.start())

        presets = load_presets()
        row = ttk.Frame(self.root)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Presets:").pack(side="left")
        self.preset_var = tk.StringVar(value="(choose)")
        menu = ttk.OptionMenu(
            row, self.preset_var, "(choose)", *presets.keys(),
            command=lambda name: self.task_var.set(presets.get(name, "")))
        menu.pack(side="left", fill="x", expand=True)

        row2 = ttk.Frame(self.root)
        row2.pack(fill="x", **pad)
        self.dry_var = tk.BooleanVar(value=self.cfg.dry_run)
        ttk.Checkbutton(row2, text="Dry-run (plan only, no clicking)",
                        variable=self.dry_var).pack(side="left")
        ttk.Button(row2, text="Run", command=self.start).pack(side="right")
        stop = tk.Button(row2, text="■ STOP", bg="#c0392b", fg="white",
                         font=("Segoe UI", 12, "bold"), command=self.stop)
        stop.pack(side="right", padx=8)

        self.status_var = tk.StringVar(value="Idle. Dry-run is ON by default.")
        ttk.Label(self.root, textvariable=self.status_var,
                  wraplength=500).pack(anchor="w", **pad)
        ttk.Label(
            self.root,
            text="Kill switch: STOP button, Esc twice, or Ctrl+Alt+Q. "
                 "Credentials/payment are always blocked.",
            foreground="#666").pack(anchor="w", **pad)

    def _bind_kill_switch(self) -> None:
        def on_esc(_event):
            self._esc_count += 1
            if self._esc_count >= 2:
                self.stop()
                self._esc_count = 0
            self.root.after(800, lambda: setattr(self, "_esc_count", 0))
        self.root.bind("<Escape>", on_esc)
        try:
            from pynput import keyboard
            self._hotkeys = keyboard.GlobalHotKeys(
                {"<ctrl>+<alt>+q": self.stop})
            self._hotkeys.start()
        except Exception:  # noqa: BLE001 - hotkey is best-effort
            self._hotkeys = None

    # -- agent wiring ------------------------------------------------------
    def _set_status(self, msg: str) -> None:
        self.root.after(0, self.status_var.set, msg)

    def _confirm(self, step: PlannedStep, reason: str) -> bool:
        answer: dict = {}
        done = threading.Event()

        def ask():
            answer["ok"] = messagebox.askyesno(
                "bunkidive — confirm action",
                f"{step.command}\n\nIntent: {step.intent or '(none)'}\n"
                f"Why asking: {reason}\n\nProceed?")
            done.set()
        self.root.after(0, ask)
        done.wait(timeout=self.cfg.confirm_timeout_s)
        return bool(answer.get("ok", False))

    def start(self) -> None:
        task = self.task_var.get().strip()
        if not task:
            self._set_status("Type a task first.")
            return
        self.cfg.dry_run = bool(self.dry_var.get())
        planner = OllamaPlanner(self.cfg.ollama_url, self.cfg.model,
                                self.cfg.planner_timeout_s,
                                self.cfg.temperature)
        ok, detail = planner.health()
        if not ok:
            self._set_status(detail)
            return
        try:
            from .capture import ScreenCapture
            capture = ScreenCapture(self.cfg.monitor,
                                    self.cfg.frame_long_edge)
            executor = (DryRunExecutor() if self.cfg.dry_run
                        else PyAutoGuiExecutor())
        except RuntimeError as exc:
            self._set_status(str(exc))
            return
        self.agent = Agent(self.cfg, planner, capture, executor,
                           confirm=self._confirm, status=self._set_status)
        threading.Thread(target=self._run, args=(task,),
                         daemon=True).start()

    def _run(self, task: str) -> None:
        assert self.agent is not None
        result = self.agent.run(task)
        self._set_status(f"{result.status}: {result.summary} "
                         f"({result.steps_executed} executed, "
                         f"{result.steps_blocked} blocked, "
                         f"{result.steps_declined} declined)")

    def stop(self) -> None:
        if self.agent:
            self.agent.stop()
        self._set_status("STOP pressed.")

    def mainloop(self) -> None:
        self.root.mainloop()


def main() -> None:
    BunkiDiveUI().mainloop()


if __name__ == "__main__":
    main()
