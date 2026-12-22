"""Moves the running client to a given state before a capture or a test: Quick Access open or
closed, Home, a route, a click.

Expressions that need `SteamUIStore` run in the SharedJSContext; DOM work runs in the window
that draws it.
"""
from __future__ import annotations

import json
import time
from typing import Any

from ...lib import run
from .cdp import Session, open_session


def _selectors():
    from ...lib import selectors

    return selectors


_IS_QAM_OPEN_EXPR = """
(function(){
  var qam = document.querySelector('[class*="QuickAccessMenu"], [class*="quickaccessmenu"]');
  if (!qam) return false;
  var cs = getComputedStyle(qam);
  return cs.display !== 'none' && cs.visibility !== 'hidden' && cs.opacity !== '0';
})()
"""

_MODAL_OPEN_CHECK = """
(function(){
  var els = document.querySelectorAll('[class*=Modal]');
  for (var i = 0; i < els.length; i++) {
    if (els[i].getBoundingClientRect().height > 50) return true;
  }
  return false;
})()
"""


def _eval_in(host: str, port: int, title: str, expr: str) -> Any:
    """Run `expr` in the target whose title holds `title`; None when it cannot be reached."""
    try:
        session = open_session(host, port, title)
    except (OSError, RuntimeError):
        return None
    try:
        return session.evaluate(expr)
    except (OSError, RuntimeError):
        return None
    finally:
        session.close()


def _bp_eval(host: str, port: int, expr: str) -> Any:
    return _eval_in(host, port, "Big Picture", expr)


def _sjc_eval(host: str, port: int, expr: str) -> Any:
    return _eval_in(host, port, "SharedJSContext", expr)


def _qam_eval(host: str, port: int, expr: str) -> Any:
    return _eval_in(host, port, "QuickAccess", expr)


def _mainmenu_eval(host: str, port: int, expr: str) -> Any:
    return _eval_in(host, port, "MainMenu", expr)


_ESCAPE = {"key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}


def _escape_bp(host: str, port: int, count: int = 1) -> None:
    try:
        session = open_session(host, port, "Big Picture")
    except (OSError, RuntimeError):
        return
    try:
        for _ in range(count):
            session.call("Input.dispatchKeyEvent", {"type": "keyDown", **_ESCAPE})
            time.sleep(0.08)
            session.call("Input.dispatchKeyEvent", {"type": "keyUp", **_ESCAPE})
            time.sleep(0.12)
    finally:
        session.close()


def _is_qam_open(host: str, port: int) -> bool:
    return _bp_eval(host, port, _IS_QAM_OPEN_EXPR) is True


def _dismiss_bp_modal(host: str, port: int, max_tries: int = 4) -> None:
    """Escape only while a modal is open: on a clean Home it would open the client's menu."""
    for _ in range(max_tries):
        if _bp_eval(host, port, _MODAL_OPEN_CHECK) is not True:
            return
        _escape_bp(host, port, 1)
        time.sleep(0.5)


def _quiet_eval(sjc: Session, expr: str, settle_ms: int) -> Any:
    try:
        result = sjc.evaluate(expr)
    except (OSError, RuntimeError):
        result = None
    time.sleep(settle_ms / 1000.0)
    return result


def open_qam(sjc: Session, settle_ms: int = 1500) -> None:
    _quiet_eval(sjc, run.bundled("nav/open-qam"), settle_ms)


def close_qam(sjc: Session, settle_ms: int = 800) -> None:
    _quiet_eval(sjc, run.bundled("nav/close-qam"), settle_ms)


def navigate_home(sjc: Session, settle_ms: int = 2000) -> None:
    _quiet_eval(sjc, run.bundled("nav/home"), settle_ms)


def home_via_mainmenu(sjc: Session, host: str, port: int, settle_ms: int = 3000) -> bool:
    """Open the client's main menu and pick its top entry, Home in every language, which also
    closes overlays. True when the menu was used."""
    opened = sjc.evaluate(run.bundled("nav/open-menu"))
    if not (isinstance(opened, str) and opened.startswith("open-")):
        return False
    time.sleep(1.5)
    if _mainmenu_eval(host, port, run.bundled("nav/menu-top")) != "clicked":
        return False
    time.sleep(max(settle_ms / 1000.0, 3.0))
    return True


_NAVIGATE_EXPR = """((route) => {
  const inst = SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
  if (inst?.Navigate) { inst.Navigate(route); return 'instance.Navigate'; }
  if (inst?.m_Navigator?.LibraryTab) { inst.m_Navigator.LibraryTab(); return 'navigator.LibraryTab'; }
  try { Router.Navigate(route); return 'router'; } catch (e) {}
  return 'failed';
})(%s)"""


def navigate(sjc: Session, route: str, settle_ms: int = 2000) -> None:
    if route in ("/library/home", "/library"):
        navigate_home(sjc, settle_ms=settle_ms)
        return
    _quiet_eval(sjc, _NAVIGATE_EXPR % json.dumps(route), settle_ms)


def navigate_about(sjc: Session, settle_ms: int = 2000) -> None:
    navigate(sjc, _selectors().ABOUT_ROUTE, settle_ms)


def navigate_settings(sjc: Session, settle_ms: int = 2000) -> None:
    navigate(sjc, _selectors().SETTINGS_ROUTE, settle_ms)


def _mouse_click(host: str, port: int, x: float, y: float) -> bool:
    try:
        session = open_session(host, port, "Big Picture")
    except (OSError, RuntimeError):
        return False
    try:
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            session.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})
        return True
    finally:
        session.close()


def click_element_after_text(host: str, port: int, anchor_text: str, settle_ms: int = 1500) -> bool:
    """Click the tab-strip item right after the one labelled `anchor_text`, with a real mouse
    click: for a label that cannot be matched itself, because the same text is drawn elsewhere or
    the strip upper-cases it."""
    coords = _bp_eval(host, port, run.bundled("nav/after-text", text=anchor_text))
    if not coords:
        return False
    pos = json.loads(coords)
    if not _mouse_click(host, port, pos["x"], pos["y"]):
        return False
    time.sleep(settle_ms / 1000.0)
    return True


_CLICK_SVG_EXPR = """((hint, index) => {
  const found = Array.from(document.querySelectorAll('button')).filter((b) => (b.innerHTML || '').includes(hint));
  if (!found[index]) return 'not-found';
  found[index].click();
  return 'clicked';
})(%s, %d)"""


def click_qam_button(host: str, port: int, svg_hint: str, index: int = 0) -> bool:
    """Click the `index`-th Quick Access button whose SVG markup holds `svg_hint`."""
    return _qam_eval(host, port, _CLICK_SVG_EXPR % (json.dumps(svg_hint), index)) == "clicked"


def click_selector(sjc: Session, selector: str, settle_ms: int = 600) -> bool:
    expr = (f"(() => {{ const el = document.querySelector({json.dumps(selector)}); "
            "if (!el) return 'not found'; el.click(); return 'ok'; })()")
    return _quiet_eval(sjc, expr, settle_ms) == "ok"


def await_selector(sjc: Session, selector: str, timeout_ms: int = 5000, interval_ms: int = 200) -> bool:
    """True once `selector` matches, False after `timeout_ms`."""
    deadline = time.time() + timeout_ms / 1000.0
    expr = f"!!document.querySelector({json.dumps(selector)})"
    while time.time() < deadline:
        if sjc.evaluate(expr) is True:
            return True
        time.sleep(interval_ms / 1000.0)
    return False


def dismiss_bp_modals(host: str, port: int) -> None:
    _sjc_eval(host, port, run.bundled("nav/home"))
    time.sleep(1.0)


def ensure_bp_clean(sjc: Session, host: str, port: int) -> None:
    """Get to Home with nothing over it: close a modal, navigate, and if the project's Home mount
    is still missing, go through the main menu, then a Big Picture navigation."""
    _dismiss_bp_modal(host, port)
    navigate_home(sjc, settle_ms=2000)
    mount = _selectors().HOME_MOUNT_ID
    if _bp_eval(host, port, f"!!document.getElementById({json.dumps(mount)})") is True:
        return
    if home_via_mainmenu(sjc, host, port):
        return
    _bp_eval(host, port, run.bundled("nav/home"))
    time.sleep(3.0)
