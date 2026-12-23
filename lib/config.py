"""Settings: the environment first, then the `DECK_*` and `DECKPROBE_*` keys of the nearest `.env`
going up from the checkout, then `deckprobe.config.json`."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, Optional, Tuple

from .cdp import DEFAULT_PORT

ROOT = Path(__file__).resolve().parent.parent
PREFIXES = ("DECK_", "DECKPROBE_")
SUDO_KEY = "DECK_SUDO_PASS"
CONFIG_NAME = "deckprobe.config.json"

CONFIG_ENV_MAP = {
    "diag_dirs": "DECKPROBE_DIAG_DIRS",
    "uitests_suites_dir": "DECKPROBE_UITESTS_SUITES_DIR",
    "screenshots_scenarios_dir": "DECKPROBE_SCREENSHOTS_SCENARIOS_DIR",
    "screenshots_dir": "DECKPROBE_SCREENSHOTS_DIR",
    "videos_scenarios_dir": "DECKPROBE_VIDEOS_SCENARIOS_DIR",
    "videos_dir": "DECKPROBE_VIDEOS_DIR",
    "uitests_dir": "DECKPROBE_UITESTS_DIR",
    "snippet_dirs": "DECKPROBE_SNIPPET_DIRS",
    "perf_bench_config": "DECKPROBE_PERF_BENCH_CONFIG",
    "texts_dirs": "DECKPROBE_TEXTS_DIRS",
}
# Values that are not paths on this machine, taken as they are.
CONFIG_VALUE_MAP = {
    "plugins_dir": "DECKPROBE_PLUGINS_DIR",
    "plugin_service": "DECKPROBE_PLUGIN_SERVICE",
    "plugin_root_owned": "DECKPROBE_PLUGIN_ROOT_OWNED",
    "plugin_host_global": "DECKPROBE_PLUGIN_HOST_GLOBAL",
    "plugin_host_resource": "DECKPROBE_PLUGIN_HOST_RESOURCE",
}

# Kept out of os.environ so no child process ever inherits it.
_hidden: Dict[str, str] = {}


def find_upwards(name: str, start: Path = ROOT) -> Optional[Path]:
    for folder in (start, *start.parents):
        if (folder / name).is_file():
            return folder / name
    return None


def parse_env(text: str) -> Dict[str, str]:
    """The `DECK_*` and `DECKPROBE_*` pairs of a `.env`; every other line is ignored."""
    pairs = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        key = key.strip()
        if sep and key.startswith(PREFIXES):
            pairs[key] = value.strip().strip("\"'")
    return pairs


def env_file() -> Optional[Path]:
    named = os.environ.get("DECKPROBE_ENV_FILE")
    return Path(named) if named else find_upwards(".env")


def load_env_file(path: Optional[Path] = None) -> None:
    path = path or env_file()
    if not path or not path.is_file():
        return
    for key, value in parse_env(path.read_text(encoding="utf-8")).items():
        target = _hidden if key == SUDO_KEY else os.environ
        target.setdefault(key, value)


def _paths(value: object, base: Path) -> str:
    items = value if isinstance(value, list) else str(value).split(os.pathsep)
    return os.pathsep.join(str(base / str(item)) for item in items if item)


def load_config_file(path: Optional[Path] = None) -> None:
    """Project `deckprobe.config.json` into `DECKPROBE_*` variables, relative paths anchored at
    the file's folder. Variables already set win."""
    path = path or find_upwards(CONFIG_NAME)
    if not path:
        return
    config = json.loads(path.read_text(encoding="utf-8"))
    selectors = {k: v for k, v in (config.get("selectors") or {}).items() if v is not None}
    for key, value in selectors.items():
        os.environ.setdefault(f"DECKPROBE_{key}", str(value))
    _export(config, CONFIG_ENV_MAP, lambda value: _paths(value, path.parent))
    _export(config, CONFIG_VALUE_MAP, _value)


def _export(config: dict, names: Dict[str, str], convert) -> None:
    for key, name in names.items():
        if key in config:
            os.environ.setdefault(name, convert(config[key]))


def _value(value: object) -> str:
    return ",".join(map(str, value)) if isinstance(value, list) else str(value)


def bootstrap() -> None:
    """Load the settings once per process; safe to call again."""
    exported = os.environ.pop(SUDO_KEY, None)
    if exported is not None:
        _hidden[SUDO_KEY] = exported
    load_env_file()
    load_config_file()


def sudo_password() -> str:
    """For `sudo -S` standard input only."""
    return _hidden.get(SUDO_KEY, "")


def endpoint() -> Tuple[str, int]:
    """The debugger's host and port, loopback by default."""
    host = os.environ.get("DECK_CDP_HOST") or "127.0.0.1"
    port = os.environ.get("DECK_CDP_PORT") or str(DEFAULT_PORT)
    if not port.isdigit():
        raise SystemExit(f"DECK_CDP_PORT is not a port number: {port!r}")
    return host, int(port)


def output_dir(kind: str) -> Path:
    """Where captures go: DECKPROBE_<KIND>_DIR, or a folder in the user's cache, outside any repo."""
    named = os.environ.get(f"DECKPROBE_{kind.upper()}_DIR")
    if named:
        return Path(named).expanduser()
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache) / "deckprobe" / kind


def path_list(name: str) -> list:
    return [Path(p) for p in os.environ.get(name, "").split(os.pathsep) if p]
