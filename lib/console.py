"""Print a target's console messages and uncaught exceptions as they arrive."""
from __future__ import annotations

import json
import socket
import sys
import time
from typing import Any, Dict, Optional

from .cdp import Session, WebSocketClosed, recv_message

_QUIET = ("log", "info", "debug")


def line(msg: Dict[str, Any], everything: bool) -> Optional[str]:
    """The line to print for one event, or None to skip it."""
    method, params = msg.get("method", ""), msg.get("params", {})
    if method == "Runtime.consoleAPICalled":
        kind = params.get("type", "log")
        texts = [a.get("value") or a.get("description") or "" for a in params.get("args", []) if isinstance(a, dict)]
        return None if kind in _QUIET and not everything else f"[{kind}] {' | '.join(map(str, texts))[:300]}"
    if method == "Runtime.exceptionThrown":
        details = params.get("exceptionDetails", {})
        description = (details.get("exception") or {}).get("description", "")
        return f"[exception] {details.get('text', '')} :: {description[:300]}"
    if method == "Log.entryAdded":
        entry = params.get("entry", {})
        level = entry.get("level", "log")
        return (
            None
            if level in _QUIET + ("verbose",) and not everything
            else f"[log/{level}] {entry.get('text', '')[:300]}"
        )
    return None


def follow(session: Session, duration: int = 0, everything: bool = False) -> int:
    session.send("Runtime.enable")
    session.send("Log.enable")
    print(f"console of {session.target.get('title')}; Ctrl-C to stop", file=sys.stderr)
    deadline = time.time() + duration if duration > 0 else None
    session.sock.settimeout(1.0)
    shown = 0
    try:
        while deadline is None or time.time() < deadline:
            shown += _next(session, everything)
    except (KeyboardInterrupt, WebSocketClosed):
        pass
    print(f"({shown} messages)", file=sys.stderr)
    return 0


def _next(session: Session, everything: bool) -> int:
    try:
        raw = recv_message(session.sock)
    except socket.timeout:
        return 0
    text = line(json.loads(raw or b"{}"), everything)
    if text:
        print(text, flush=True)
    return 1 if text else 0
