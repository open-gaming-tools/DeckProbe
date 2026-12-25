"""Blacks out chosen elements while a capture is taken, so names, avatars and art stay out of it.

The style element is added just before the capture and removed right after. Besides selectors,
two named sets are understood: `@account` (the client's avatars, account and friend names, and
anything marked `data-deckprobe-mask`) and `@layout` (every text, image and video hidden, for a
capture that shows only the layout).
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import Iterator, List, Optional

STYLE_ID = "deckprobe-mask"
VARIABLE = "DECKPROBE_MASK_SELECTORS"

# `@account`: avatars, account and friend names, and anything marked `data-deckprobe-mask`.
ACCOUNT = [
    ".avatarHolder",
    ".avatarFrame",
    ".avatarStatus",
    'img[src*="avatar" i]',
    '[class*="personaName" i]',
    '[class*="playerName" i]',
    "[data-deckprobe-mask]",
]
LAYOUT = "@layout"
LAYOUT_RULE = (
    "img, video, canvas, svg image { visibility: hidden !important; }"
    " [style*=background-image] { background-image: none !important; }"
    " *, *::placeholder { color: transparent !important; text-shadow: none !important;"
    " caret-color: transparent !important; }"
)
PRESETS = {"@account": ACCOUNT}


def expand(chosen: List[str]) -> List[str]:
    """Selectors with each named set replaced by its selectors; `@layout` stays as it is."""
    out: List[str] = []
    for item in chosen:
        out.extend(PRESETS.get(item, [item]))
    return out


def selectors(extra: Optional[List[str]] = None) -> List[str]:
    named = [s.strip() for s in os.environ.get(VARIABLE, "").split(",")]
    return expand([s for s in [*named, *(extra or [])] if s])


def rule(chosen: List[str]) -> str:
    blacked = [s for s in chosen if s != LAYOUT]
    parts = [", ".join(blacked) + " { filter: brightness(0) !important; }"] if blacked else []
    if LAYOUT in chosen:
        parts.append(LAYOUT_RULE)
    return " ".join(parts)


def add_expression(chosen: List[str]) -> str:
    return (
        f"(() => {{ const s = document.createElement('style'); s.id = {json.dumps(STYLE_ID)};"
        f" s.textContent = {json.dumps(rule(chosen))}; document.head.appendChild(s); return true; }})()"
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


@contextmanager
def also(*chosen: str) -> Iterator[None]:
    """Adds selectors or named sets to every capture taken while the block runs."""
    before = os.environ.get(VARIABLE)
    os.environ[VARIABLE] = ",".join(filter(None, [before, *chosen]))
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(VARIABLE, None)
        else:
            os.environ[VARIABLE] = before
