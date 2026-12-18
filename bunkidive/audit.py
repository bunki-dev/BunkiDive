"""Audit log: append-only JSONL, one line per decision.

Records timestamp, task, command, planner intent, safety verdict and the
screenshot's SHA-256 — never the screenshot itself, never typed text
beyond its length. If the agent ever does something surprising, this is
the black-box recorder that explains why.
"""
from __future__ import annotations

import json
import time
from pathlib import Path


class AuditLog:
    def __init__(self, path: str | Path = "bunkidive-audit.jsonl"):
        self.path = Path(path)

    def record(self, *, task: str, command: str, intent: str, verdict: str,
               reason: str, frame_sha256: str = "", dry_run: bool = True,
               outcome: str = "") -> dict:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "task": task,
            "command": command,
            "intent": intent,
            "verdict": verdict,
            "reason": reason,
            "frame_sha256": frame_sha256,
            "dry_run": dry_run,
            "outcome": outcome,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read_all(self) -> list[dict]:
        if not self.path.is_file():
            return []
        return [json.loads(line) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line]
