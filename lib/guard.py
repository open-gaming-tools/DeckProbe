"""Probe discipline for a live client: levels, allowed methods and the checks made before a batch.

Nothing here sends anything. `check_message` runs on every message before it goes out, so a
refusal always means the message was never sent.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional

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
# N3 changes come from a diagnostic build of the hub, so the probe itself gains nothing at N3.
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
    "Runtime.callFunctionOn": {"objectId", "functionDeclaration", "arguments", "returnByValue", "silent", "awaitPromise"},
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

LOOPBACK = ("127.0.0.1", "::1")
DEFAULT_TIMEOUT_MS = 1000
MAX_TIMEOUT_MS = 5000
DEADLINE_S = 10.0
MAX_RESULT_BYTES = 64 * 1024
SLOW_MS = 50.0
SETTLE_S = 10.0
LIST_INTERVAL_S = 1.0
OBJECT_GROUP = "shProbe"
SCRATCH_PREFIX = "__shProbe_"
SHARED_CONTEXT = "SharedJSContext"
HUB_PROCESS = "shelveshub"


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
    if method == "Runtime.evaluate":
        _check_evaluate(level, params)
    elif method == "Runtime.callFunctionOn":
        if not params.get("objectId") or not isinstance(params.get("functionDeclaration"), str):
            raise Refused("Runtime.callFunctionOn needs an objectId and a functionDeclaration")
        if params.get("returnByValue") is not True or params.get("silent") is not True:
            raise Refused("Runtime.callFunctionOn must return by value and be silent")
        arguments = params.get("arguments", [])
        if not isinstance(arguments, list) or not all(_is_argument(a) for a in arguments):
            raise Refused("Runtime.callFunctionOn takes each argument as {value} or {objectId}")
    elif method == "Runtime.getProperties":
        if not params.get("objectId"):
            raise Refused("Runtime.getProperties needs an objectId")
        if any(params.get(k) is not v for k, v in PROPERTY_LISTING.items()):
            raise Refused("Runtime.getProperties lists own properties only, with no preview and accessors left uncalled "
                          "(ownProperties true, accessorPropertiesOnly false, generatePreview false)")
    elif method == "Runtime.releaseObjectGroup":
        if params.get("objectGroup") != OBJECT_GROUP:
            raise Refused(f"only the {OBJECT_GROUP!r} object group is released")
    elif method in ("Runtime.addBinding", "Runtime.removeBinding"):
        if not str(params.get("name", "")).startswith(SCRATCH_PREFIX):
            raise Refused(f"{method}: the binding name must start with {SCRATCH_PREFIX}")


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
    by_value = params.get("returnByValue") is True
    group = params.get("objectGroup")
    if level == "N0":
        if not by_value or params.get("awaitPromise") or group is not None:
            raise Refused("N0 reads return by value, without awaitPromise or an object group")
    elif group is not None and group != OBJECT_GROUP:
        raise Refused(f"objects are kept only in the {OBJECT_GROUP!r} group")
    elif not by_value and group is None:
        raise Refused(f"an object returned by reference goes in the {OBJECT_GROUP!r} group")


def check_http_path(path: str) -> None:
    if path not in HTTP_PATHS:
        raise Refused(f"HTTP {path} is not allowed; only {', '.join(HTTP_PATHS)}")


def loopback_address(host: str, port: int) -> str:
    """Resolve `host` and return the loopback address to connect to; an SSH tunnel counts."""
    name = host
    for prefix in ("http://", "https://", "ws://", "wss://"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    name = name.strip("[]")
    try:
        infos = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise Refused(f"cannot resolve {host!r}: {e}") from None
    addresses = {info[4][0] for info in infos}
    outside = sorted(addresses - set(LOOPBACK))
    if outside or not addresses:
        raise Refused(
            f"{host} resolves to {', '.join(outside) or 'nothing'}; the probe only talks to "
            "127.0.0.1 or ::1 (reach a device through an SSH tunnel)"
        )
    return "127.0.0.1" if "127.0.0.1" in addresses else "::1"


class SessionLock:
    """At most one probe session per debugger port on this machine. The lock file stays behind
    on purpose: removing a file another process may already have open would split the lock."""

    def __init__(self, port: int, lock_dir: Optional[str] = None):
        directory = lock_dir or os.environ.get("DECKPROBE_LOCK_DIR") or "/tmp"
        self.path = os.path.join(directory, f"shprobe-{port}.lock")
        self._fd: Optional[int] = None

    def __enter__(self) -> "SessionLock":
        import fcntl  # POSIX only: the probe runs on macOS and SteamOS

        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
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


def check_no_hub() -> None:
    """A manual probe never runs beside the hub. Only sees this machine: through a tunnel the
    operator checks the device with `pgrep -fl shelveshub`."""
    name = os.environ.get("DECKPROBE_HUB_PROCESS") or HUB_PROCESS
    if not shutil.which("pgrep"):
        return
    found = subprocess.run(["pgrep", "-x", name], capture_output=True, text=True)
    if found.stdout.strip():
        raise Refused(f"{name} is running here (pid {' '.join(found.stdout.split())}); stop it first")


def target_key(targets: List[Dict[str, Any]]) -> List[tuple]:
    return sorted((t.get("id", ""), t.get("type", ""), t.get("title", ""), t.get("url", "")) for t in targets)


def wait_until_settled(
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
