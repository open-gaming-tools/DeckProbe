"""What the screenshot and video runners share: loading a project's scenarios and running them."""
from __future__ import annotations

import importlib
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Set, Tuple

Scenario = Tuple[str, Callable]


@dataclass
class Outcome:
    made: List[Path] = field(default_factory=list)
    failed: List[Tuple[str, str]] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)


def load(folder: str, label: str) -> None:
    """Import every `*.py` in `folder` but those starting with `_`, as a package named after the
    folder, so scenarios can import their siblings relatively."""
    path = Path(folder).resolve()
    if not path.is_dir():
        print(f"[{label}] no scenarios folder at {path}", file=sys.stderr)
        return
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    for file in sorted(path.glob("*.py")):
        if not file.name.startswith("_"):
            _import(f"{path.name}.{file.stem}", file.name, label)


def _import(module: str, name: str, label: str) -> None:
    try:
        importlib.import_module(module)
    except Exception as e:  # a broken scenario must not stop the others from loading
        print(f"[{label}] failed to load {name}: {e}", file=sys.stderr)


def only_set(text: str) -> Optional[Set[str]]:
    names = {s.strip() for s in text.split(",") if s.strip()}
    return names or None


def run_all(scenarios: List[Scenario], only: Optional[Set[str]], call: Callable[[Callable], dict]) -> Outcome:
    outcome = Outcome()
    for name, fn in scenarios:
        if only is None or name in only:
            _run_one(name, fn, call, outcome)
    return outcome


def _run_one(name: str, fn: Callable, call: Callable[[Callable], dict], outcome: Outcome) -> None:
    print(f"[{name}] running")
    started = time.time()
    try:
        results = call(fn)
    except Exception as e:  # one scenario's failure is reported, and the next one runs
        outcome.failed.append((name, str(e)))
        print(f"  x {name}: {e}")
        return
    if not results:
        # Scenarios return nothing on purpose when the device lacks what they show.
        outcome.skipped.append(name)
        print(f"  - {name}: no output")
    for file_name, path in (results or {}).items():
        _record(name, file_name, path, started, outcome)


def _record(name: str, file_name: str, path: Optional[Path], started: float, outcome: Outcome) -> None:
    if path and path.exists():
        outcome.made.append(path)
        print(f"  -> {file_name} ({path.stat().st_size // 1024} KB) in {time.time() - started:.1f}s")
    else:
        outcome.failed.append((name, f"no output for {file_name}"))


def report(outcome: Outcome, noun: str) -> int:
    print(f"\n{len(outcome.made)} {noun}")
    if outcome.skipped:
        print(f"Skipped {len(outcome.skipped)} with no output: {', '.join(outcome.skipped)}")
    for name, message in outcome.failed:
        print(f"Failed {name}: {message}")
    return 1 if outcome.failed else 0
