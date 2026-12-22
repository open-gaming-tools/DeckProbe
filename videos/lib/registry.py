"""Scenario registry for videos, the same shape as the screenshot one."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Tuple

from ...screenshots.lib.cdp import Session

ScenarioFn = Callable[[Session, str, int, Path], Dict[str, Path]]

ALL_SCENARIOS: List[Tuple[str, ScenarioFn]] = []


def register(name: str):
    def deco(fn: ScenarioFn) -> ScenarioFn:
        ALL_SCENARIOS.append((name, fn))
        return fn
    return deco
