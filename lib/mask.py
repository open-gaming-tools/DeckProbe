"""Blacks out chosen elements while a capture is taken, so names, avatars and art stay out of it.

The style element is added just before the capture and removed right after.
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import Iterator, List, Optional

STYLE_ID = "deckprobe-mask"


def selectors(extra: Optional[List[str]] = None) -> List[str]:
    named = [s.strip() for s in os.environ.get("DECKPROBE_MASK_SELECTORS", "").split(",")]
    return [s for s in [*named, *(extra or [])] if s]


def add_expression(chosen: List[str]) -> str:
    rule = ", ".join(chosen) + " { filter: brightness(0) !important; }"
    return (
        f"(() => {{ const s = document.createElement('style'); s.id = {json.dumps(STYLE_ID)};"
        f" s.textContent = {json.dumps(rule)}; document.head.appendChild(s); return true; }})()"
    )


def remove_expression() -> str:
    return f"(() => {{ document.getElementById({json.dumps(STYLE_ID)})?.remove(); return true; }})()"


@contextmanager
def masked(session, chosen: List[str]) -> Iterator[None]:
    if not chosen:
        yield
        return
    session.evaluate(add_expression(chosen))
    try:
        yield
    finally:
        session.evaluate(remove_expression())
