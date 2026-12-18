"""Command-line entry point.

  bunkidive ui --web                web interface (recommended)
  bunkidive ui --web --demo         interface with simulated planner/frames
  bunkidive ui                      Tkinter overlay (fallback)
  bunkidive run "task" [--live]     headless run; dry-run unless --live
      [--provider local|openai|anthropic|gemini|openrouter|custom]
      [--model NAME]                API provider = faster, costs tokens,
                                    screen images leave the PC (gate stays local)
  bunkidive doctor                  check provider, model, optional deps
  bunkidive evals                   offline eval scorecard
  bunkidive presets                 list preset tasks
"""
from __future__ import annotations

import argparse
import sys

from .config import effective_frame_edge, effective_model, load_config
from .planner import make_planner
from .presets import load_presets
from .providers import (get_provider, mask_key, privacy_warning,
                        resolve_api_key)


def _doctor(cfg) -> int:
    planner = make_planner(cfg)
    ok, detail = planner.health()
    print(("OK  " if ok else "FAIL") + f" planner: {detail}")
    # Model matrix + fallback chain probes (plain-English verdicts).
    from .models import parse_fallback_chain, probe_verdict
    chain = [(cfg.provider, effective_model(cfg))] + \
        parse_fallback_chain(getattr(cfg, "fallback_chain", "") or "")
    seen = set()
    for pid, model in chain:
        if (pid, model) in seen:
            continue
        seen.add((pid, model))
        try:
            from .planner import _make_one
            probe = _make_one(cfg, pid, model)
            import time as _t
            t0 = _t.perf_counter()
            pok, pdetail = probe.health()
            latency = round((_t.perf_counter() - t0) * 1000)
            verdict = probe_verdict(
                pid, probe.model, reachable=pok,
                model_present=pok if pid == "local" else None,
                latency_ms=latency,
                vision=getattr(probe.profile, "vision", None))
            print(f"{'OK  ' if verdict['ok'] else 'FAIL'} model "
                  f"{pid}:{probe.model} — {verdict['verdict']} "
                  f"({pdetail})")
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL model {pid}:{model} — {exc}")
    # Browser (CDP) + program (UIA) backend checks.
    try:
        from .browser import make_browser_backend
        b = make_browser_backend(cfg.browser_cdp_url)
        bok, bdetail = b.health()
        print(("OK  " if bok else "----") + f" browser mode: {bdetail}")
    except Exception as exc:  # noqa: BLE001
        print(f"---- browser mode unavailable: {exc}")
    try:
        from .program import make_program_backend
        pr = make_program_backend()
        if pr is None:
            print("---- program mode unavailable on this machine "
                  "(Windows + pip install 'bunkidive[program]')")
        else:
            pok, pdetail = pr.health()
            print(("OK  " if pok else "----") + f" program mode: {pdetail}")
    except Exception as exc:  # noqa: BLE001
        print(f"---- program mode unavailable: {exc}")
    print(f"mode: {cfg.mode} (auto = detect per task; browser/program "
          f"fall back to screen vision)")
    provider = get_provider(cfg.provider)
    if provider.kind != "ollama":
        print(f"     provider: {provider.label} | model: "
              f"{effective_model(cfg)} | key: "
              f"{mask_key(resolve_api_key(provider.id)) or 'not set'}")
        print(f"     {privacy_warning(provider.id)}")
    else:
        print("     provider: Local (Ollama) — zero token cost, "
              "screen never leaves this PC")
    for mod, extra in (("mss", "capture"), ("PIL", "capture"),
                       ("pyautogui", "control"), ("pynput", "control"),
                       ("faster_whisper", "voice"),
                       ("playwright", "browser"),
                       ("pywinauto", "program")):
        try:
            __import__(mod)
            print(f"OK   {mod} installed")
        except ImportError:
            print(f"---- {mod} missing (pip install 'bunkidive[{extra}]')")
    print(f"dry_run default: {cfg.dry_run} | model: {effective_model(cfg)} | "
          f"frame long edge: {effective_frame_edge(cfg)}px JPEG q{cfg.jpeg_quality} | "
          f"streaming: {cfg.stream}")
    return 0 if ok else 1


def _run(cfg, task: str, live: bool, guide: bool = False,
         mode: str | None = None) -> int:
    from .agent import Agent
    from .capture import ScreenCapture
    from .executor import DryRunExecutor, ModeExecutor, PyAutoGuiExecutor
    if mode:
        cfg.mode = mode

    cfg.dry_run = not live
    cfg.guide_mode = guide
    planner = make_planner(cfg)
    ok, detail = planner.health()
    if not ok:
        print(detail, file=sys.stderr)
        return 1
    warning = privacy_warning(cfg.provider)
    if warning:
        print(warning)
    planner.warm_up()
    capture = ScreenCapture(cfg.monitor, effective_frame_edge(cfg),
                            jpeg_quality=cfg.jpeg_quality)
    # Guide mode only points and narrates — never clicks or types.
    base = (DryRunExecutor() if (cfg.dry_run or cfg.guide_mode)
            else PyAutoGuiExecutor())
    browser = program = None
    try:
        from .browser import make_browser_backend
        browser = make_browser_backend(cfg.browser_cdp_url)
    except Exception:  # noqa: BLE001 - vision fallback
        pass
    if cfg.program_enabled:
        try:
            from .program import make_program_backend
            program = make_program_backend()
        except Exception:  # noqa: BLE001
            pass
    executor = ModeExecutor(
        base, browser, program,
        dry_run=bool(cfg.dry_run or cfg.guide_mode))

    def confirm(step, reason):
        print(f"\nCONFIRM: {step.command}\n  intent: {step.intent}\n"
              f"  why: {reason}")
        return input("Proceed? [y/N] ").strip().lower() == "y"

    agent = Agent(cfg, planner, capture, executor, confirm=confirm,
                  status=lambda m: print(m),
                  browser=browser, program=program)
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
    for p_ in (ui_p,):
        p_.add_argument("--provider", default=None,
                        help="local (default) | openai | anthropic | "
                             "gemini | openrouter | custom")
        p_.add_argument("--model", default=None, help="planner model name")
    run_p = sub.add_parser("run")
    run_p.add_argument("task")
    run_p.add_argument("--live", action="store_true",
                       help="actually click/type (default: dry-run)")
    run_p.add_argument("--guide", action="store_true",
                       help="guide mode: point and narrate, never click")
    run_p.add_argument("--provider", default=None,
                       help="local (default) | openai | anthropic | "
                            "gemini | openrouter | custom")
    run_p.add_argument("--model", default=None, help="planner model name")
    run_p.add_argument("--mode", default=None,
                       choices=["auto", "screen", "browser", "program"],
                       help="auto (default) | screen vision | browser DOM "
                            "| program UI Automation")
    run_p.add_argument("--fallback", default=None,
                       help='model fallback chain, e.g. '
                            '"openai:gpt-5-mini, local:qwen3-vl:8b"')
    sub.add_parser("doctor")
    sub.add_parser("evals")
    sub.add_parser("presets")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    if getattr(args, "provider", None):
        cfg.provider = args.provider
    if getattr(args, "fallback", None):
        cfg.fallback_chain = args.fallback
    if getattr(args, "model", None):
        if get_provider(cfg.provider).kind == "ollama":
            cfg.model = args.model
        else:
            cfg.provider_model = args.model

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
        return _run(cfg, args.task, args.live, guide=args.guide,
                    mode=args.mode)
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
