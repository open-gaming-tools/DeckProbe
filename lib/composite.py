"""The whole screen as the device's compositor draws it, every window included, through gamescope's
screenshot request (a property on the X root window, removed right after). The masks go on the
named targets for the capture and come off afterwards; the file on the device is deleted once it
is copied here."""
from __future__ import annotations

import secrets
import time
from contextlib import ExitStack
from pathlib import Path
from typing import List

from . import device, mask, run

PROPERTY = "GAMESCOPECTRL_DEBUG_REQUEST_SCREENSHOT"
SHOT = "/tmp/gamescope.png"


def request_script(folder: str) -> str:
    return "; ".join([
        "export DISPLAY=:0",
        f"rm -f {SHOT}",
        f"xprop -root -f {PROPERTY} 32c -set {PROPERTY} 2",
        "sleep 1.5",
        f"xprop -root -remove {PROPERTY}",
        f"mkdir -p {folder}",
        f"mv {SHOT} {folder}/screen.png",
    ])


def _mask_targets(stack: ExitStack, targets: List[str], chosen: List[str]) -> None:
    for target in targets if chosen else []:
        try:
            session = run.connect(target)
        except (OSError, RuntimeError):
            continue
        stack.callback(session.close)
        stack.enter_context(mask.masked(session, chosen))


def capture(out: Path, targets: List[str], chosen: List[str], where: str = "") -> Path:
    folder = f"/tmp/deckprobe-composite-{secrets.token_hex(4)}"
    try:
        with ExitStack() as stack:
            _mask_targets(stack, targets, chosen)
            # The masks have to be on screen before the compositor's next frame.
            time.sleep(0.6 if chosen else 0)
            device.checked(request_script(folder), where)
        out.parent.mkdir(parents=True, exist_ok=True)
        device.copy(out, f"{folder}/screen.png", where, back=True)
    finally:
        device.run(f"rm -rf {folder}", where)
    return out
