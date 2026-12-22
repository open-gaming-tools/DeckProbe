"""The bindings a function closes over, read through the debugger domain.

The debugger is turned on only for the read and turned off again before returning. Function
text and binding values are never read: each binding comes back as its name and kind.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .cdp import Session, is_loopback, resolve

GROUP = "deckprobe-scopes"
_PATH = re.compile(r"^[A-Za-z_$][\w$]*(\.(?:[A-Za-z_$][\w$]*|\d+))*$")


class ScopeError(RuntimeError):
    pass


def check_path(path: str) -> str:
    if not _PATH.match(path):
        raise ScopeError(f"{path!r} is not a dotted path such as `a.b.c`")
    return path


def check_loopback(host: str, port: int) -> None:
    if not is_loopback(resolve(host, port)):
        raise ScopeError(f"{host} is not loopback; scopes are read only through a local port or a tunnel")


def read(session: Session, path: str, limit: int = 200) -> Dict[str, Any]:
    check_path(path)
    session.call("Debugger.enable")
    try:
        session.call("Debugger.setSkipAllPauses", {"skip": True})
        return {"path": path, "scopes": _scopes(session, _function(session, path), limit)}
    finally:
        _restore(session)


def _restore(session: Session) -> None:
    for method, params in (("Runtime.releaseObjectGroup", {"objectGroup": GROUP}), ("Debugger.disable", None)):
        try:
            session.call(method, params)
        except (OSError, RuntimeError, TimeoutError):
            pass


def _function(session: Session, path: str) -> str:
    params = {"expression": path, "objectGroup": GROUP, "returnByValue": False, "silent": True}
    result = session.call("Runtime.evaluate", params).get("result", {})
    found = result.get("result", {})
    if "exceptionDetails" in result or found.get("type") != "function":
        raise ScopeError(f"{path} is not a function")
    return found["objectId"]


def _properties(session: Session, object_id: str) -> Dict[str, Any]:
    params = {"objectId": object_id, "ownProperties": True, "generatePreview": False}
    return session.call("Runtime.getProperties", params).get("result", {})


def _scopes(session: Session, function_id: str, limit: int) -> List[Dict[str, Any]]:
    internal = _properties(session, function_id).get("internalProperties", [])
    holder = next((p["value"] for p in internal if p.get("name") == "[[Scopes]]"), None)
    if not holder or "objectId" not in holder:
        return []
    scopes = []
    for entry in _properties(session, holder["objectId"]).get("result", []):
        value = entry.get("value", {})
        if value.get("objectId") and not value.get("description", "").startswith("Global"):
            scopes.append({"scope": value.get("description", "?"), **_bindings(session, value["objectId"], limit)})
    return scopes


def _bindings(session: Session, scope_id: str, limit: int) -> Dict[str, Any]:
    found = _properties(session, scope_id).get("result", [])
    names = {p["name"]: _kind(p.get("value", {})) for p in found if "name" in p}
    shown = dict(sorted(names.items())[:limit])
    return {"count": len(names), "truncated": len(names) > limit, "bindings": shown}


def _kind(value: Dict[str, Any]) -> str:
    return value.get("className") or value.get("subtype") or value.get("type", "?")
