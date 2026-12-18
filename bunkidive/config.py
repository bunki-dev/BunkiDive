"""Configuration: TOML file + defaults tuned for Bhanuka's PC.

Defaults assume: Windows, 32GB RAM, AMD GPU with 12GB VRAM, Ollama on
localhost serving qwen3-vl:8b (fits in 12GB at Q4, reads screens well).
Copy config.example.toml to config.toml and edit; every field is optional.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    tomllib = None


@dataclass
class Config:
    # Planner (local Ollama — zero token cost, screen never leaves the PC)
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3-vl:8b"
    planner_timeout_s: float = 120.0
    temperature: float = 0.1

    # Capture
    frame_long_edge: int = 1280      # downscale screenshots to this
    change_threshold: float = 0.02   # fraction of sampled pixels that must
                                     # change before a new frame is sent
    monitor: int = 1                 # mss monitor index (1 = primary)

    # Agent loop
    max_steps: int = 40
    step_pause_s: float = 0.6        # let the UI settle between actions
    dry_run: bool = True             # DEFAULT ON. Flip only when trusted.
    guide_mode: bool = False         # point/draw + narrate, never click/type

    # Safety
    allowlist_apps: tuple = ("Firefox", "Chrome", "Edge", "Explorer",
                             "Notepad", "VS Code")
    confirm_timeout_s: float = 60.0  # no answer = treat as "no"

    # Audit (JSONL; hashes only, screenshots are never stored)
    audit_path: str = "bunkidive-audit.jsonl"

    # Web interface (localhost only — never bind beyond 127.0.0.1)
    web_port: int = 8765

    # Voice (optional extra, off by default; local faster-whisper)
    voice_enabled: bool = False
    whisper_model: str = "small.en"

    extra: dict = field(default_factory=dict)


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg = Config()
    candidates = [Path(path)] if path else [Path("config.toml"),
                                             Path.home() / ".bunkidive.toml"]
    for candidate in candidates:
        if candidate and candidate.is_file():
            if tomllib is None:
                raise RuntimeError("Python 3.11+ required for TOML config")
            data = tomllib.loads(candidate.read_text(encoding="utf-8"))
            flat = {}
            for section in data.values():
                if isinstance(section, dict):
                    flat.update(section)
            flat.update({k: v for k, v in data.items()
                         if not isinstance(v, dict)})
            for key, value in flat.items():
                if hasattr(cfg, key):
                    if key == "allowlist_apps":
                        value = tuple(value)
                    setattr(cfg, key, value)
                else:
                    cfg.extra[key] = value
            break
    return cfg
