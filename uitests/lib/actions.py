"""Actions UI suites share: texts in any of the plugin's languages, clicks by text or label, the
Quick Access menu and its tabs, a plugin's panel there, dialogs and the toast window.

A label is looked up in the project's message catalogs: the JSON files (one per language, a flat
object of key and text) in the folders `DECKPROBE_TEXTS_DIRS` names. So a suite says
`actions.choose(ctx, "settings.save")` and passes whatever language the device shows.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

from ...lib import config, run
from ...screenshots.lib.cdp import open_session

# The client's own tabs keep these places in the Quick Access strip, whatever the language.
CLIENT_TABS = {"notifications": 0, "quick-settings": 2, "performance": 3}
ESCAPE = {"key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27}
TOASTS_TITLE = "notificationtoasts"


@lru_cache(maxsize=None)
def _catalogs(folders: Tuple[str, ...]) -> List[dict]:
    files = [p for folder in map(Path, folders) if folder.is_dir() for p in sorted(folder.glob("*.json"))]
    return [json.loads(p.read_text(encoding="utf-8")) for p in files]


def labels(key: str) -> List[str]:
    """The texts of `key` in every catalog that has it."""
    folders = tuple(str(p) for p in config.path_list("DECKPROBE_TEXTS_DIRS"))
    return sorted({c[key] for c in _catalogs(folders) if isinstance(c.get(key), str)})


def _evaluate(ctx, where: str, expression: str):
    sessions = {"bp": ctx.eval, "sjc": ctx.eval_sjc, "qam": ctx.eval_qam}
    return sessions[where](expression)


def snippet(ctx, name: str, where: str = "bp", **args):
    return _evaluate(ctx, where, run.bundled(f"actions/{name}", **args))


def page_text(ctx, where: str = "bp") -> str:
    return _evaluate(ctx, where, "document.body.innerText") or ""


def assert_shows(ctx, *texts: str, where: str = "bp") -> None:
    text = page_text(ctx, where)
    missing = [t for t in texts if t not in text]
    assert not missing, f"not on screen: {missing}"


def assert_label(text: str, *keys: str) -> None:
    """One of the keys' labels is in `text`, in any language; innerText follows text-transform."""
    found = any(label.lower() in text.lower() for key in keys for label in labels(key))
    assert found, f"the screen shows none of {keys}"


def gamepad_glyphs(ctx) -> None:
    """Puts the footer back on the controller's glyphs after key presses switched it to a keyboard's."""
    ctx.eval_sjc("try { FocusNavController.UpdateSourceToGamepad(true) } catch (e) {}")


def escape(ctx) -> None:
    for kind in ("keyDown", "keyUp"):
        ctx.bp.call("Input.dispatchKeyEvent", {"type": kind, **ESCAPE})


def close_dialogs(ctx, selector: str, tries: int = 4) -> None:
    """Escape on the last open dialog matching `selector` until none is left; Escape reaches a
    dialog that holds the focus."""
    for _ in range(tries):
        if not snippet(ctx, "focus-last", selector=selector):
            return
        escape(ctx)
        time.sleep(0.8)


def click_text(ctx, texts, within: Optional[str] = None, where: str = "bp") -> bool:
    return bool(snippet(ctx, "click-text", where, texts=list(texts), within=within))


def choose(ctx, key: str, within: Optional[str] = None, selector: str = "", where: str = "bp",
           settle_s: float = 1.5) -> None:
    """Clicks the tab, button or radio labelled `key` in any language; `within` narrows it to the
    last element matching, such as the open dialog."""
    found = snippet(ctx, "pick", where, labels=labels(key), within=within, selector=selector)
    assert found, f"no {key} on screen"
    time.sleep(settle_s)


def quick_access(ctx, settle_ms: int = 2500):
    """Opens the Quick Access menu and answers its session."""
    ctx.open_qam(settle_ms=settle_ms)
    if ctx.qam is None:
        ctx.qam = open_session(ctx.host, ctx.port, "QuickAccess")
    return ctx.qam


def shown(ctx, selector: str) -> bool:
    return bool(snippet(ctx, "shown", "qam", selector=selector))


def strip_tab(ctx, index: int = 0, holding: str = "", settle_s: float = 2.0) -> int:
    count = snippet(ctx, "strip-tab", "qam", index=index, holding=holding) or 0
    time.sleep(settle_s)
    return count


def client_tab(ctx, name: str) -> None:
    """One of the client's own tabs: notifications, quick-settings or performance."""
    quick_access(ctx)
    strip_tab(ctx, CLIENT_TABS[name], settle_s=2.5)


def plugin_panel(ctx, name: str, selector: str, own_tab: str = "") -> None:
    """The plugin's panel in the menu, `selector` matching its root: through its own tab (the tab
    holding `own_tab`) when it has one, else through the plugin list a host keeps in the strip's
    last tab, opening the entry that shows `name`."""
    quick_access(ctx)
    for holding, index in ((own_tab, 0), ("", -1)):
        if shown(ctx, selector):
            return
        if holding or index:
            strip_tab(ctx, index, holding)
    if not shown(ctx, selector):
        click_text(ctx, [name], where="qam")
        time.sleep(2)
    assert shown(ctx, selector), f"the panel of {name} did not open in Quick Access"


def toast_shot(ctx, name: str, contains: str = "") -> None:
    """The client draws toasts in a window of their own, outside the Big Picture capture."""
    toasts = open_session(ctx.host, ctx.port, TOASTS_TITLE)
    try:
        text = toasts.evaluate("document.body.innerText") or ""
        assert contains in text, f"no toast showing {contains!r}: {text[:80]!r}"
        (ctx.out_dir / f"{name}.png").write_bytes(toasts.screenshot())
    finally:
        toasts.close()
