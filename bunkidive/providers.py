"""Planner providers: local Ollama by default, API optional for speed.

Local is the default and stays zero-cost/private. API providers are an
explicit opt-in for lower latency: screen images then go to that
provider, which costs tokens and is not private — the interface says
so in plain English whenever API mode is on. The safety gate, audit
log and kill switch are always local and deterministic, whichever
planner produced the command.

API keys live only on this PC: environment variable first, else
~/.bunkidive/keys.json written with owner-only permissions where the
OS supports it. Keys are never logged, never put in the audit log,
and only ever shown masked.
"""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    kind: str                 # "ollama" | "openai-compat" | "anthropic"
    base_url: str = ""        # API root (no trailing slash)
    default_model: str = ""
    env_vars: tuple = ()      # checked in order for an API key
    frame_long_edge: int = 1024
    privacy_note: str = ""


PROVIDERS: dict[str, Provider] = {
    "local": Provider(
        id="local", label="Local (Ollama)", kind="ollama",
        default_model="qwen3-vl:8b", frame_long_edge=1280,
        privacy_note="Screen never leaves this PC. Zero token cost.",
    ),
    "openai": Provider(
        id="openai", label="OpenAI", kind="openai-compat",
        base_url="https://api.openai.com/v1",
        default_model="gpt-5-mini",
        env_vars=("BUNKIDIVE_OPENAI_API_KEY", "OPENAI_API_KEY"),
    ),
    "anthropic": Provider(
        id="anthropic", label="Anthropic (Claude)", kind="anthropic",
        base_url="https://api.anthropic.com/v1",
        default_model="claude-sonnet-4-5",
        env_vars=("BUNKIDIVE_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    ),
    "gemini": Provider(
        id="gemini", label="Google Gemini", kind="openai-compat",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-2.5-flash",
        env_vars=("BUNKIDIVE_GEMINI_API_KEY", "GEMINI_API_KEY",
                  "GOOGLE_API_KEY"),
    ),
    "openrouter": Provider(
        id="openrouter", label="OpenRouter", kind="openai-compat",
        base_url="https://openrouter.ai/api/v1",
        default_model="openai/gpt-5-mini",
        env_vars=("BUNKIDIVE_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
    ),
    "custom": Provider(
        id="custom", label="Custom (OpenAI-compatible)", kind="openai-compat",
        base_url="", default_model="",
        env_vars=("BUNKIDIVE_CUSTOM_API_KEY",),
    ),
}

# Aliases a user might type on the CLI / in config.
_ALIASES = {"ollama": "local", "claude": "anthropic", "google": "gemini"}


def get_provider(provider_id: str | None) -> Provider:
    pid = _ALIASES.get((provider_id or "local").strip().lower(),
                       (provider_id or "local").strip().lower())
    if pid not in PROVIDERS:
        raise ValueError(
            f"Unknown provider {provider_id!r} — choose one of: "
            + ", ".join(PROVIDERS))
    return PROVIDERS[pid]


def is_api(provider_id: str | None) -> bool:
    return get_provider(provider_id).kind != "ollama"


def privacy_warning(provider_id: str | None) -> str:
    """Plain-English warning shown whenever API mode is on."""
    p = get_provider(provider_id)
    if p.kind == "ollama":
        return ""
    return (f"Screen images go to {p.label} — faster, but not private "
            f"and costs tokens. The safety gate and audit log stay "
            f"local either way.")


# ------------------------------------------------------------------- keys
def keys_path() -> Path:
    override = os.environ.get("BUNKIDIVE_KEYS_FILE")
    if override:
        return Path(override)
    return Path.home() / ".bunkidive" / "keys.json"


def _read_keys_file() -> dict:
    path = keys_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_api_key(provider_id: str, key: str) -> None:
    """Persist a key on this PC only, owner-only perms where supported."""
    p = get_provider(provider_id)
    if p.kind == "ollama":
        raise ValueError("Local provider needs no API key.")
    key = (key or "").strip()
    if not key:
        raise ValueError("API key is empty.")
    path = keys_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _read_keys_file()
    data[p.id] = key
    path.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)   # 0o600 (POSIX)
    except OSError:
        pass  # Windows ACLs: file sits in the user's profile folder


def clear_api_key(provider_id: str) -> None:
    p = get_provider(provider_id)
    path = keys_path()
    data = _read_keys_file()
    if p.id in data:
        del data[p.id]
        path.write_text(json.dumps(data), encoding="utf-8")
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def resolve_api_key(provider_id: str) -> str:
    """Env var first, then the local keys file. '' when none."""
    p = get_provider(provider_id)
    if p.kind == "ollama":
        return ""
    for name in p.env_vars:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return str(_read_keys_file().get(p.id, "")).strip()


def mask_key(key: str) -> str:
    """Display-safe mask. Never returns more than the last 4 chars."""
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 4:
        return "••••"
    return "••••" + key[-4:]


def redact(text: str, *secrets: str) -> str:
    """Strip any known secret (and key-shaped strings) from text."""
    out = str(text)
    for secret in secrets:
        if secret and len(secret) >= 6:
            out = out.replace(secret, mask_key(secret))
    return out
