"""Preset tasks, customised for Bhanuka's job hunt and projects.

Edit presets.toml next to the app (or ~/.bunkidive-presets.toml) to add
your own. A preset is just a named task string — the safety gate still
applies to every step it produces.
"""
from __future__ import annotations

import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    tomllib = None

DEFAULT_PRESETS: dict[str, str] = {
    "SEEK saved jobs":
        "Open the browser, go to au.seek.com, open my saved jobs / "
        "shortlist, and tell me the newest AI engineer roles listed. "
        "Do not apply to anything.",
    "My GitHub profile":
        "Open the browser and go to github.com/bunki-dev, then tell me "
        "which repositories are pinned.",
    "roomsense repo":
        "Open the browser and go to github.com/bunki-dev/roomsense, "
        "then summarise the README's eval scorecard.",
    "LinkedIn":
        "Open the browser and go to linkedin.com/in/bhanuka-samarakkody, "
        "then tell me if there are any new messages or notifications. "
        "Do not send or reply to anything.",
    "Coles careers":
        "Open the browser, go to careers.colesgroup.com.au and search "
        "for AI engineer roles in Melbourne. Do not apply to anything.",
}


def load_presets(path: str | Path | None = None) -> dict[str, str]:
    presets = dict(DEFAULT_PRESETS)
    candidates = [Path(path)] if path else [
        Path("presets.toml"), Path.home() / ".bunkidive-presets.toml"]
    for candidate in candidates:
        if candidate and candidate.is_file() and tomllib is not None:
            data = tomllib.loads(candidate.read_text(encoding="utf-8"))
            table = data.get("presets", data)
            for name, task in table.items():
                if isinstance(task, str):
                    presets[name] = task
            break
    return presets
