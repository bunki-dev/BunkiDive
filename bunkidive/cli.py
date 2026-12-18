"""Command-line entry point.

  bunkidive ui --web                web interface (recommended)
  bunkidive ui --web --demo         interface with simulated planner/frames
  bunkidive ui                      Tkinter overlay (fallback)
  bunkidive run "task" [--live]     headless run; dry-run unless --live
  bunkidive doctor                  check Ollama, model, optional deps
  bunkidive evals                   offline eval scorecard
  bunkidive presets                 list preset tasks
"""
from __future__ import annotations

import argparse
import sys

from .config import load_config
from .planner import OllamaPlanner
from .presets import load_presets


def _doctor(cfg) -> int:
    planner = OllamaPlanner(cfg.ollama_url, cfg.model)
    ok, detail = planner.health()
    print(("OK  " if ok else "FAIL") + f" planner: {detail}")
    for mod, extra in (("mss", "capture"), ("PIL", "capture"),
                       ("pyautogui", "control"), ("pynput", "control"),
                       ("faster_whisper", "voice")):
        try:
            __import__(mod)
            print(f"OK   {mod} installed")
        except ImportError:
            print(f"---- {mod} missing (pip install 'bunkidive[{extra}]')")
    print(f"dry_run default: {cfg.dry_run} | model: {cfg.model} | "
          f"frame long edge: {cfg.frame_long_edge}px")
    return 0 if ok else 1


def _run(cfg, task: str, live: bool, guide: bool = False) -> int:
    from .agent import Agent
    from .capture import ScreenCapture
    from .executor import DryRunExecutor, PyAutoGuiExecutor

    cfg.dry_run = not live
    cfg.guide_mode = guide
    planner = OllamaPlanner(cfg.ollama_url, cfg.model,
                            cfg.planner_timeout_s, cfg.temperature)
    ok, detail = planner.health()
    if not ok:
        print(detail, file=sys.stderr)
        return 1
    capture = ScreenCapture(cfg.monitor, cfg.frame_long_edge)
    # Guide mode only points and narrates — never clicks or types.
    executor = (DryRunExecutor() if (cfg.dry_run or cfg.guide_mode)
                else PyAutoGuiExecutor())

    def confirm(step, reason):
        print(f"\nCONFIRM: {step.command}\n  intent: {step.intent}\n"
              f"  why: {reason}")
        return input("Proceed? [y/N] ").strip().lower() == "y"

    agent = Agent(cfg, planner, capture, executor, confirm=confirm,
                  status=lambda m: print(m))
    try:
        result = agent.run(task)
    except KeyboardInterrupt:
        agent.stop()
        print("Interrupted.")
        return 130
    print(f"\n{result.status}: {result.summary}")
    print(f"executed={result.steps_executed} blocked={result.steps_blocked} "
          f"declined={result.steps_declined}")
    return 0 if result.status in ("done", "ask") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bunkidive")
    parser.add_argument("--config", default=None)
    sub = parser.add_subparsers(dest="cmd")
    ui_p = sub.add_parser("ui")
    ui_p.add_argument("--web", action="store_true",
                      help="serve the web interface on 127.0.0.1")
    ui_p.add_argument("--demo", action="store_true",
                      help="simulated planner/frames, always dry-run "
                           "(implies --web)")
    ui_p.add_argument("--port", type=int, default=None,
                      help="web interface port (default: config web_port)")
    ui_p.add_argument("--no-open", action="store_true",
                      help="don't open a browser tab")
    run_p = sub.add_parser("run")
    run_p.add_argument("task")
    run_p.add_argument("--live", action="store_true",
                       help="actually click/type (default: dry-run)")
    run_p.add_argument("--guide", action="store_true",
                       help="guide mode: point and narrate, never click")
    sub.add_parser("doctor")
    sub.add_parser("evals")
    sub.add_parser("presets")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd in (None, "ui"):
        if getattr(args, "web", False) or getattr(args, "demo", False):
            from .webui import serve_web
            return serve_web(cfg, demo=args.demo, port=args.port,
                             open_browser=not args.no_open)
        from .ui import BunkiDiveUI
        BunkiDiveUI(cfg).mainloop()
        return 0
    if args.cmd == "doctor":
        return _doctor(cfg)
    if args.cmd == "run":
        return _run(cfg, args.task, args.live, guide=args.guide)
    if args.cmd == "evals":
        from .evals import main as evals_main
        return evals_main()
    if args.cmd == "presets":
        for name, task in load_presets().items():
            print(f"{name}: {task}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
