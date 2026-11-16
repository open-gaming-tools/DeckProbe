"""Run-folder records: `audit.jsonl` (one line per message sent), `targets.jsonl` (each HTTP
target listing) and `results.jsonl` (what each read returned)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

MAX_STRING = 512


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def truncate(value: Any, limit: int = MAX_STRING) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return f"{value[:limit]}…(+{len(value) - limit} chars)"
    if isinstance(value, dict):
        return {k: truncate(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [truncate(v, limit) for v in value]
    return value


class RunFolder:
    def __init__(self, path: str):
        os.makedirs(path, exist_ok=True)
        self.path = path

    def _append(self, name: str, record: Dict[str, Any]) -> None:
        # Opened per line so a crash still leaves every earlier line on disk.
        with open(os.path.join(self.path, name), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": utc_now(), **record}, ensure_ascii=False) + "\n")

    def audit(self, **record: Any) -> None:
        if "params" in record:
            record["params"] = truncate(record["params"])
        self._append("audit.jsonl", record)

    def targets(self, batch: str, targets: List[Dict[str, Any]]) -> None:
        keep = ("id", "type", "title", "url")
        self._append("targets.jsonl", {"batch": batch, "targets": [{k: t.get(k) for k in keep} for t in targets]})

    def result(self, **record: Any) -> None:
        self._append("results.jsonl", record)
