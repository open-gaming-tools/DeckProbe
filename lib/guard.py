"""Rules for the guarded probe: levels, allowed methods and the checks made before a run.

Nothing here sends anything. `check_message` runs on every message before it goes out, so a
refusal always means the message was never sent.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional

from .cdp import LOOPBACK, is_loopback, resolve

LEVELS = ("N0", "N1", "N2", "N3")

_N0 = frozenset({"Runtime.evaluate"})
_N1 = _N0 | {
    "Runtime.enable",
    "Runtime.disable",
    "Inspector.enable",
    "Runtime.callFunctionOn",
    "Runtime.getProperties",
    "Runtime.releaseObjectGroup",
    # The heap's used and total size, read without a collection.
    "Runtime.getHeapUsage",
}
_N2 = _N1 | {"Runtime.addBinding", "Runtime.removeBinding"}
# At N3 the changes come from the build under test, so the probe itself gains nothing.
ALLOWED = {"N0": _N0, "N1": _N1, "N2": _N2, "N3": _N2}

# Refused at every level, before the allowlist. A name ending in "." covers the whole domain.
NEVER = (
    "Page.reload",
    "Page.navigate",
    "Page.close",
    "Page.addScriptToEvaluateOnNewDocument",
    "Target.closeTarget",
    "Target.setAutoAttach",
    "Runtime.runIfWaitingForDebugger",
    "Browser.close",
    "Debugger.",
    "Emulation.",
    "Input.",
)

_PARAMS = {
    "Runtime.evaluate": {"expression", "returnByValue", "silent", "timeout", "awaitPromise", "objectGroup"},
    "Runtime.callFunctionOn": {
        "objectId",
        "functionDeclaration",
        "arguments",
        "returnByValue",
        "silent",
        "awaitPromise",
    },
    "Runtime.getProperties": {"objectId", "ownProperties", "accessorPropertiesOnly", "generatePreview"},
    "Runtime.releaseObjectGroup": {"objectGroup"},
    "Runtime.getHeapUsage": set(),
    "Runtime.addBinding": {"name", "executionContextName"},
    "Runtime.removeBinding": {"name"},
}

# Own and internal properties as they are: no preview of what they hold, and an accessor comes
# back as its getter and setter, never called.
PROPERTY_LISTING = {"ownProperties": True, "accessorPropertiesOnly": False, "generatePreview": False}

# /json/new, /json/close and /json/activate act on targets, so only these two are read.
HTTP_PATHS = ("/json/version", "/json/list")

DEFAULT_TIMEOUT_MS = 1000
MAX_TIMEOUT_MS = 5000
DEADLINE_S = 10.0
MAX_RESULT_BYTES = 64 * 1024
SLOW_MS = 50.0
SETTLE_S = 10.0
LIST_INTERVAL_S = 1.0
OBJECT_GROUP = "deckprobe"
SCRATCH_PREFIX = "__deckprobe_"
# The earlier prefix still works for binding names until the next minor version.
SCRATCH_PREFIXES = (SCRATCH_PREFIX, "__shProbe_")
SHARED_CONTEXT = "SharedJSContext"


class Refused(Exception):
    """The probe discipline does not allow this message or session; nothing was sent."""


def check_level(level: str) -> str:
    if level not in LEVELS:
        raise Refused(f"unknown level {level!r}; use one of {', '.join(LEVELS)}")
    return level


def is_never(method: str) -> bool:
    return any(method == n or (n.endswith(".") and method.startswith(n)) for n in NEVER)


def check_message(level: str, method: str, params: Optional[Dict[str, Any]] = None) -> None:
    check_level(level)
    params = params or {}
    if is_never(method):
        raise Refused(f"{method} is never allowed, at any level")
    if method not in ALLOWED[level]:
        raise Refused(f"{method} is not allowed at {level}")
    extra = sorted(set(params) - _PARAMS.get(method, set()))
    if extra:
        raise Refused(f"{method}: parameters not allowed: {', '.join(extra)}")
    _SHAPES.get(method, lambda _level, _params: None)(level, params)


def _check_call(_level: str, params: Dict[str, Any]) -> None:
    if not params.get("objectId") or not isinstance(params.get("functionDeclaration"), str):
        raise Refused("Runtime.callFunctionOn needs an objectId and a functionDeclaration")
    if params.get("returnByValue") is not True or params.get("silent") is not True:
        raise Refused("Runtime.callFunctionOn must return by value and be silent")
    arguments = params.get("arguments", [])
    if not isinstance(arguments, list) or not all(_is_argument(a) for a in arguments):
        raise Refused("Runtime.callFunctionOn takes each argument as {value} or {objectId}")


def _check_listing(_level: str, params: Dict[str, Any]) -> None:
    if not params.get("objectId"):
        raise Refused("Runtime.getProperties needs an objectId")
    if any(params.get(k) is not v for k, v in PROPERTY_LISTING.items()):
        raise Refused("Runtime.getProperties lists own properties only, with no preview and accessors left uncalled "
                      "(ownProperties true, accessorPropertiesOnly false, generatePreview false)")


def _check_release(_level: str, params: Dict[str, Any]) -> None:
    if params.get("objectGroup") != OBJECT_GROUP:
        raise Refused(f"only the {OBJECT_GROUP!r} object group is released")


def _check_binding(_level: str, params: Dict[str, Any]) -> None:
    if not str(params.get("name", "")).startswith(SCRATCH_PREFIXES):
        raise Refused(f"a binding name must start with {SCRATCH_PREFIX}")


def _is_argument(argument: Any) -> bool:
    if not isinstance(argument, dict) or len(argument) != 1:
        return False
    return "value" in argument or (isinstance(argument.get("objectId"), str) and bool(argument["objectId"]))


def _check_evaluate(level: str, params: Dict[str, Any]) -> None:
    if not isinstance(params.get("expression"), str):
        raise Refused("Runtime.evaluate needs an expression")
    if params.get("silent") is not True:
        raise Refused("Runtime.evaluate must be silent")
    timeout = params.get("timeout")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 0 < timeout <= MAX_TIMEOUT_MS:
        raise Refused(f"Runtime.evaluate needs a timeout of 1 to {MAX_TIMEOUT_MS} ms")
    (_check_n0_read if level == "N0" else _check_kept)(params)


def _check_n0_read(params: Dict[str, Any]) -> None:
    if params.get("returnByValue") is not True or params.get("awaitPromise") or params.get("objectGroup") is not None:
        raise Refused("N0 reads return by value, without awaitPromise or an object group")


def _check_kept(params: Dict[str, Any]) -> None:
    group = params.get("objectGroup")
    if group is not None and group != OBJECT_GROUP:
        raise Refused(f"objects are kept only in the {OBJECT_GROUP!r} group")
    if params.get("returnByValue") is not True and group is None:
        raise Refused(f"an object returned by reference goes in the {OBJECT_GROUP!r} group")


_SHAPES: Dict[str, Callable[[str, Dict[str, Any]], None]] = {
    "Runtime.evaluate": _check_evaluate,
    "Runtime.callFunctionOn": _check_call,
    "Runtime.getProperties": _check_listing,
    "Runtime.releaseObjectGroup": _check_release,
    "Runtime.addBinding": _check_binding,
    "Runtime.removeBinding": _check_binding,
}


def check_http_path(path: str) -> None:
    if path not in HTTP_PATHS:
        raise Refused(f"HTTP {path} is not allowed; only {', '.join(HTTP_PATHS)}")


def loopback_address(host: str, port: int) -> str:
    """Resolve `host` and return the loopback address to connect to; an SSH tunnel counts. Unlike
    the other commands, the guarded probe never takes a LAN address."""
    try:
        addresses = resolve(host, port)
    except OSError as e:
        raise Refused(f"cannot resolve {host!r}: {e}") from None
    if not is_loopback(addresses):
        outside = sorted(addresses - set(LOOPBACK))
        raise Refused(f"{host} resolves to {', '.join(outside) or 'nothing'}; the probe only talks to "
                      "127.0.0.1 or ::1 (reach a device through an SSH tunnel)")
    return "127.0.0.1" if "127.0.0.1" in addresses else "::1"


class SessionLock:
    """At most one probe session per debugger port for this user. The lock file stays behind on
    purpose: removing a file another process may already have open would split the lock."""

    def __init__(self, port: int, lock_dir: Optional[str] = None):
        directory = lock_dir or os.environ.get("DECKPROBE_LOCK_DIR") or tempfile.gettempdir()
        self.path = os.path.join(directory, f"deckprobe-{port}.lock")
        self._fd: Optional[int] = None

    def __enter__(self) -> "SessionLock":
        import fcntl  # POSIX only: the probe runs on macOS, Linux and SteamOS

        fd = _open_own(self.path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = os.read(fd, 32).decode(errors="replace").strip() or "?"
            os.close(fd)
            raise Refused(f"another probe session is open ({self.path}, pid {holder})") from None
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self._fd = fd
        return self

    def __exit__(self, *exc: Any) -> None:
        import fcntl

        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def _open_own(path: str) -> int:
    # A shared /tmp could hold a link or someone else's file under the same name.
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as e:
        raise Refused(f"cannot open the lock {path}: {e}") from None
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise Refused(f"the lock {path} belongs to someone else")
    return fd


def exclusive_process() -> str:
    # DECKPROBE_HUB_PROCESS is the earlier name, read until the next minor version.
    return os.environ.get("DECKPROBE_EXCLUSIVE_PROCESS") or os.environ.get("DECKPROBE_HUB_PROCESS") or ""


def check_exclusive() -> None:
    """Refuse while the process named by DECKPROBE_EXCLUSIVE_PROCESS runs on this machine; it only
    sees this machine, so through a tunnel check the device yourself."""
    name = exclusive_process()
    if not name or not shutil.which("pgrep"):
        return
    found = subprocess.run(["pgrep", "-x", name], capture_output=True, text=True)
    if found.stdout.strip():
        raise Refused(f"{name} is running here (pid {' '.join(found.stdout.split())}); stop it first")


def target_key(targets: List[Dict[str, Any]]) -> List[tuple]:
    return sorted((t.get("id", ""), t.get("type", ""), t.get("title", ""), t.get("url", "")) for t in targets)


def settled_targets(
    list_targets: Callable[[], List[Dict[str, Any]]],
    settle: float = SETTLE_S,
    give_up: float = 60.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> List[Dict[str, Any]]:
    """List the targets once a second until the list has not changed for `settle` seconds."""
    start = clock()
    targets = list_targets()
    key, since = target_key(targets), clock()
    while clock() - since < settle:
        if clock() - start > give_up:
            raise Refused(f"the target list did not stay unchanged for {settle:.0f} s within {give_up:.0f} s")
        sleep(LIST_INTERVAL_S)
        targets = list_targets()
        current = target_key(targets)
        if current != key:
            key, since = current, clock()
    return targets


def shared_context(targets: List[Dict[str, Any]], title: str = SHARED_CONTEXT) -> Dict[str, Any]:
    matches = [t for t in targets if t.get("title") == title]
    if len(matches) != 1:
        raise Refused(f"expected exactly one target titled {title!r}, found {len(matches)}")
    return matches[0]
