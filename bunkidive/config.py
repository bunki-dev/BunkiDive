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
    # Planner provider. "local" (Ollama) is the default: zero token
    # cost, screen never leaves the PC. API providers (openai,
    # anthropic, gemini, openrouter, custom) trade privacy + tokens
    # for lower latency; the safety gate stays local either way.
    provider: str = "local"
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3-vl:8b"      # local model; provider_model for API
    provider_model: str = ""         # API model ("" = provider default)
    api_base_url: str = ""           # custom OpenAI-compatible endpoint
    planner_timeout_s: float = 120.0
    temperature: float = 0.1
    stream: bool = True              # dispatch each command as its line lands
    keep_alive: str = "30m"          # keep the local model warm in VRAM
    max_output_tokens: int = 220     # commands are short; cap generation
    history_n: int = 5               # last-N steps sent to the planner

    # Capture
    frame_long_edge: int = 1280      # local downscale target
    frame_long_edge_api: int = 1024  # API frames: smaller = faster upload
    jpeg_quality: int = 72
    change_threshold: float = 0.02   # fraction of sampled pixels that must
                                     # change before a new frame is sent
    crop_changed: bool = False       # also send a crop of the changed region
    unchanged_resend_every: int = 3  # resend frame after N unchanged steps
    monitor: int = 1                 # mss monitor index (1 = primary)

    # Agent loop
    max_steps: int = 40
    step_pause_s: float = 0.35       # let the UI settle between actions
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

    # Modes: auto (detect per task) | screen (vision) | browser (DOM
    # via Chrome DevTools Protocol) | program (Windows UI Automation).
    mode: str = "auto"
    browser_cdp_url: str = "http://127.0.0.1:9222"
    program_enabled: bool = True
    # Model fallback chain, e.g. "openai:gpt-5-mini, local:qwen3-vl:8b"
    # — tried in order when the primary stalls/errors/speaks nonsense.
    fallback_chain: str = ""
    semantic_cap: int = 40          # max DOM/UIA elements sent to planner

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
    # Environment overrides (handy for CLI/provider switching).
    if os.environ.get("BUNKIDIVE_PROVIDER"):
        cfg.provider = os.environ["BUNKIDIVE_PROVIDER"]
    if os.environ.get("BUNKIDIVE_MODEL"):
        cfg.provider_model = os.environ["BUNKIDIVE_MODEL"]
    return cfg


def effective_model(cfg: Config) -> str:
    """Model name for the active provider (provider default if unset)."""
    from .providers import get_provider
    provider = get_provider(cfg.provider)
    if provider.kind == "ollama":
        return cfg.model or provider.default_model
    return cfg.provider_model or provider.default_model


def effective_frame_edge(cfg: Config) -> int:
    from .providers import get_provider
    if get_provider(cfg.provider).kind == "ollama":
        return cfg.frame_long_edge
    return cfg.frame_long_edge_api
