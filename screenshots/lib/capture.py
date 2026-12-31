"""Screenshot helpers: the Big Picture window, or the Quick Access panel clipped to its box.

Elements named in DECKPROBE_MASK_SELECTORS are blacked out while each capture is taken.
"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Optional

from ...lib import mask, run
from .cdp import Session, find_target, list_targets

# A panel capture under this size is a blank frame from the compositor.
QAM_CAPTURE_BLANK_THRESHOLD = 20_000

QAM_TITLE_SUBSTRING = "QuickAccess"
BIGPICTURE_TITLE_SUBSTRING = "Big Picture"
SHARED_JS_TITLE_SUBSTRING = "SharedJSContext"


def _scope() -> str:
    from ...lib import selectors

    return selectors.QAM_SCOPE_SEL


# A modal's blurred backdrop bleeds onto its content on the window's own surface; the system
# surface draws it right, so captures switch surfaces only while a modal is open.
_MODAL_PRESENT_EXPR = """
Array.from(document.querySelectorAll('[class*=ModalOverlay],[class*=ModalPosition]'))
  .some((el) => el.getBoundingClientRect().height > 50)
"""

_REPAINT_EXPR = """
((scope) => {
  const s = document.querySelector(scope) || document.body;
  s.scrollTop += 1; s.scrollTop -= 1;
  const f = document.activeElement;
  if (f && f.blur) f.blur();
  if (f && f.focus) f.focus();
})(%s)
"""


def _capture(session: Session, out_path: Path, clip: Optional[dict] = None, from_surface: bool = True) -> Path:
    session.call("Page.enable")
    params: dict = {"format": "png"}
    if not from_surface:
        params["fromSurface"] = False
    if clip:
        params.update(clip=clip, captureBeyondViewport=False)
    with mask.masked(session, mask.selectors()):
        data = session.call("Page.captureScreenshot", params).get("result", {}).get("data", "")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(base64.b64decode(data) if data else b"")
    return out_path


def _qam_panel_clip(session: Session) -> Optional[dict]:
    try:
        rect = session.evaluate(run.bundled("capture/qam-box", scope=_scope()))
    except (OSError, RuntimeError):
        return None
    if not isinstance(rect, dict) or rect.get("width", 0) < 50 or rect.get("height", 0) < 50:
        return None
    return rect


def _open(host: str, port: int, title: str) -> Optional[Session]:
    target = find_target(list_targets(host, port), title)
    return Session.open(host, port, target) if target else None


def _modal_open(session: Session) -> bool:
    try:
        return session.evaluate(_MODAL_PRESENT_EXPR) is True
    except (OSError, RuntimeError):
        return False


def capture_bigpicture(host: str, port: int, out_path: Path) -> Optional[Path]:
    session = _open(host, port, BIGPICTURE_TITLE_SUBSTRING)
    if not session:
        return None
    try:
        return _capture(session, out_path, from_surface=not _modal_open(session))
    finally:
        session.close()


def _qam_once(host: str, port: int, out_path: Path) -> Optional[Path]:
    session = _open(host, port, QAM_TITLE_SUBSTRING)
    if not session:
        return None
    try:
        path = _capture(session, out_path, clip=_qam_panel_clip(session))
        if path.stat().st_size > QAM_CAPTURE_BLANK_THRESHOLD:
            return path
        session.evaluate(_REPAINT_EXPR % json.dumps(_scope()))
        return None
    finally:
        session.close()


def capture_qam(host: str, port: int, out_path: Path, fallback_to_bp: bool = True) -> Optional[Path]:
    """The panel, clipped to its box. Tried up to five times while the frame comes back blank;
    Big Picture is captured instead only when there is no panel target at all."""
    if not find_target(list_targets(host, port), QAM_TITLE_SUBSTRING):
        return capture_bigpicture(host, port, out_path) if fallback_to_bp else None
    for _ in range(5):
        path = _qam_once(host, port, out_path)
        if path:
            return path
        time.sleep(0.8)
    return out_path if out_path.exists() else None


def capture(host: str, port: int, surface: str, out_path: Path) -> Optional[Path]:
    """`surface` is `bigpicture` (or `bp`) or `qam`."""
    surface = surface.lower()
    if surface in ("bigpicture", "bp", "bigpicture_window"):
        return capture_bigpicture(host, port, out_path)
    if surface in ("qam", "quickaccess"):
        return capture_qam(host, port, out_path)
    raise ValueError(f"unknown surface {surface!r}; expected 'bigpicture' or 'qam'")
