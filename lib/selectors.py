"""The selectors, routes and globals of the project under test.

Each one is read from `DECKPROBE_<NAME>`, which `deckprobe.config.json` sets from its `selectors`
block. The defaults are placeholders, so a project sets every one it uses. Read at import time,
so import this after `config.bootstrap()`.
"""
import os


def _env(name: str, default: str, earlier: str = "") -> str:
    """`earlier` is the variable's earlier name, read until the next minor version."""
    found = os.environ.get(f"DECKPROBE_{name}")
    if not found and earlier:
        found = os.environ.get(f"DECKPROBE_{earlier}")
    return found or default


HOME_MOUNT_ID = _env("HOME_MOUNT_ID", "plugin-home-root")
QAM_SCOPE_SEL = _env("QAM_SCOPE_SEL", ".plugin-qam-scope")
ROOT_SEL = _env("ROOT_SEL", ".plugin-root")
GROUP_SEL = _env("GROUP_SEL", ".plugin-group", earlier="SHELF_SEL")
ROW_SEL = _env("ROW_SEL", ".plugin-row")
CARD_SEL = _env("CARD_SEL", ".plugin-card")
FOCUS_CLASS = _env("FOCUS_CLASS", "gpfocus")
VIEWPORT_SEL = _env("VIEWPORT_SEL", ".plugin-viewport")
# The element the project's mount must come before, checked by the smoke probe when set.
BEFORE_SEL = _env("BEFORE_SEL", "", earlier="NEWS_SEL")
ABOUT_ROUTE = _env("ABOUT_ROUTE", "/plugin/about")
SETTINGS_ROUTE = _env("SETTINGS_ROUTE", "/plugin/settings")
HOST_GLOBAL = _env("HOST_GLOBAL", "")
# A global function the project exposes to switch its own UI language, called with a locale tag.
LOCALE_HOOK = _env("LOCALE_HOOK", "")


def probe_args() -> dict:
    """The values the `probe/*` snippets read as `args`."""
    return {
        "mount": HOME_MOUNT_ID,
        "viewport": VIEWPORT_SEL,
        "before": BEFORE_SEL,
        "row": ROW_SEL,
        "card": CARD_SEL,
        "focus": FOCUS_CLASS,
        "hostGlobal": HOST_GLOBAL,
    }
