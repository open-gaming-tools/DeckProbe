"""Scenario registry: `@register(name)` adds a function to `ALL_SCENARIOS` when its file is imported."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Tuple

from .cdp import Session

ScenarioFn = Callable[[Session, str, int, Path], Dict[str, Path]]

ALL_SCENARIOS: List[Tuple[str, ScenarioFn]] = []


def register(name: str):
    def deco(fn: ScenarioFn) -> ScenarioFn:
        ALL_SCENARIOS.append((name, fn))
        return fn
    return deco
