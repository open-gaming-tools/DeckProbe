"""
Generic CDP (Chrome DevTools Protocol) session wrapper for DeckProbe.

This is the canonical implementation. Both the screenshot pipeline
(deckprobe/screenshots/) and the UI test runner
(deckprobe/uitests/) import from here.

The screenshots/lib/cdp.py and uitests shims re-export this module for
backwards-compatibility with any existing import paths.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


def _normalize_host(host: str) -> str:
    for prefix in ("http://", "https://", "ws://", "wss://"):
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def list_targets(host: str, port: int, timeout: float = 5.0) -> List[Dict[str, Any]]:
    host = _normalize_host(host)
    url = f"http://{host}:{port}/json"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.load(resp)


def find_target(targets: List[Dict[str, Any]], title_substring: str) -> Optional[Dict[str, Any]]:
    needle = title_substring.lower()
    for t in targets:
        if needle in t.get("title", "").lower():
            return t
    return None


def _ws_path(target: Dict[str, Any], port: int) -> str:
    wsurl = (target.get("webSocketDebuggerUrl") or "").replace("wss://", "ws://")
    return wsurl.split(f"{port}", 1)[1]


_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WebSocketClosed(ConnectionError):
    """The peer sent a close frame or the stream ended."""


class MessageTooLarge(ValueError):
    """A message went past the reader's limit; the stream is left mid-frame, so close it."""

    def __init__(self, size: int, limit: int):
        super().__init__(f"WebSocket message of {size} bytes is over the {limit}-byte limit")
        self.size = size


def _ws_handshake(host: str, port: int, path: str) -> socket.socket:
    host = _normalize_host(host).strip("[]")
    sock = socket.create_connection((host, port), timeout=15)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        host_header = f"[{host}]" if ":" in host else host
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_header}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode())
        # One byte at a time, so any frame sent right after the headers stays in the socket.
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            chunk = sock.recv(1)
            if not chunk:
                raise RuntimeError("WebSocket handshake aborted")
            head += chunk
            if len(head) > 16384:
                raise RuntimeError("WebSocket handshake reply too long")
        lines = head.decode("latin-1").split("\r\n")
        if len(lines[0].split()) < 2 or lines[0].split()[1] != "101":
            raise RuntimeError(f"WebSocket handshake refused: {lines[0]}")
        accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
        headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
        if headers.get("sec-websocket-accept") != accept:
            raise RuntimeError("WebSocket handshake: wrong Sec-WebSocket-Accept")
    except BaseException:
        sock.close()
        raise
    return sock


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(n - len(buf), 1 << 20))
        if not chunk:
            raise WebSocketClosed("connection closed mid-frame")
        buf += chunk
    return bytes(buf)


def _mask(data: bytes, key: bytes) -> bytes:
    n = len(data)
    if not n:
        return data
    pad = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")


def _ws_send_frame(sock: socket.socket, opcode: int, raw: bytes) -> None:
    head = bytearray([0x80 | opcode])  # FIN + opcode
    n = len(raw)
    if n < 126:
        head.append(0x80 | n)
    elif n < (1 << 16):
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    key = os.urandom(4)
    sock.sendall(bytes(head) + key + _mask(raw, key))


def _ws_send(sock: socket.socket, payload: str) -> None:
    _ws_send_frame(sock, OP_TEXT, payload.encode("utf-8"))


def recv_message(sock: socket.socket, max_bytes: Optional[int] = None) -> bytes:
    """Read one whole data message: answers pings, joins continuation frames, raises
    WebSocketClosed on a close frame or end of stream and MessageTooLarge past `max_bytes`."""
    parts: List[bytes] = []
    size = 0
    while True:
        b0, b1 = _recv_exact(sock, 2)
        opcode = b0 & 0x0F
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack(">H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack(">Q", _recv_exact(sock, 8))[0]
        key = _recv_exact(sock, 4) if b1 & 0x80 else b""
        if opcode >= OP_CLOSE:
            if length > 125:
                raise WebSocketClosed(f"control frame of {length} bytes")
            payload = _mask(_recv_exact(sock, length), key) if key else _recv_exact(sock, length)
            if opcode == OP_PING:
                _ws_send_frame(sock, OP_PONG, payload)
            elif opcode == OP_CLOSE:
                try:
                    _ws_send_frame(sock, OP_CLOSE, payload[:2])
                except OSError:
                    pass
                code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
                raise WebSocketClosed(f"peer closed the WebSocket (code {code})")
            continue
        if opcode not in (OP_CONT, OP_TEXT, OP_BINARY):
            raise WebSocketClosed(f"unknown opcode {opcode:#x}")
        size += length
        if max_bytes is not None and size > max_bytes:
            raise MessageTooLarge(size, max_bytes)
        payload = _recv_exact(sock, length)
        parts.append(_mask(payload, key) if key else payload)
        if b0 & 0x80:
            return b"".join(parts)


def _ws_recv(sock: socket.socket) -> str:
    """Legacy reader: one text message, or "" once the peer has closed."""
    try:
        return recv_message(sock).decode("utf-8", errors="replace")
    except WebSocketClosed:
        return ""


@dataclass
class Session:
    """Holds a single CDP WebSocket and provides `call()` and `evaluate()`."""

    host: str
    port: int
    target: Dict[str, Any]
    sock: socket.socket
    next_id: int = 1

    @classmethod
    def open(cls, host: str, port: int, target: Dict[str, Any]) -> "Session":
        path = _ws_path(target, port)
        sock = _ws_handshake(host, port, path)
        return cls(host=host, port=port, target=target, sock=sock)

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Dict[str, Any]:
        msg_id = self.next_id
        self.next_id += 1
        payload = {"id": msg_id, "method": method}
        if params:
            payload["params"] = params
        # Extend the underlying socket recv timeout to match this call's
        # CDP-level deadline (+5 s buffer for the trailing handshake bytes
        # to flush). The socket was created with `settimeout(15)` during
        # handshake; without raising it here, any single Runtime.evaluate
        # whose JS deadline exceeds 15 s gets cut short with `socket.timeout`
        # ("timed out") long before our `TimeoutError` deadline below fires.
        try:
            self.sock.settimeout(max(timeout + 5.0, 15.0))
        except Exception:
            pass
        _ws_send(self.sock, json.dumps(payload))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = recv_message(self.sock).decode("utf-8", errors="replace")
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error on {method}: {msg['error']}")
                return msg
        raise TimeoutError(f"CDP {method} timed out after {timeout}s")

    def evaluate(self, expression: str, return_by_value: bool = True, timeout: float = 8.0) -> Any:
        msg = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": return_by_value, "awaitPromise": True},
            timeout=timeout,
        )
        result = msg.get("result", {}).get("result", {})
        if result.get("type") == "undefined":
            return None
        return result.get("value")

    def screenshot(self, timeout: float = 8.0) -> bytes:
        msg = self.call("Page.captureScreenshot", {"format": "png"}, timeout=timeout)
        data = msg.get("result", {}).get("data", "")
        import base64 as _b64
        return _b64.b64decode(data)

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def open_session(host: str, port: int, title_substring: str) -> Session:
    targets = list_targets(host, port)
    target = find_target(targets, title_substring)
    if not target:
        titles = ", ".join(t.get("title", "?") for t in targets)
        raise RuntimeError(f"No target matching '{title_substring}'. Available: {titles}")
    return Session.open(host, port, target)


def load_env(env_path: str | None = None) -> tuple[str, int]:  # noqa: C901
    """Load the CDP host and port from .env file and environment.

    DECK_CDP_HOST (a CDP-reachable address) takes precedence over DECK_HOST,
    which may be an ssh-config alias that getaddrinfo cannot resolve.
    """
    import os
    from pathlib import Path
    host = os.environ.get("DECK_HOST", "")
    cdp_host = os.environ.get("DECK_CDP_HOST", "")
    port = int(os.environ.get("DECK_CDP_PORT", "8081") or "8081")
    candidates = [env_path] if env_path else []
    # Walk up from this file to find .env in repo root
    p = Path(__file__).resolve()
    for _ in range(6):
        p = p.parent
        candidate = p / ".env"
        if candidate.exists():
            candidates.append(str(candidate))
            break
    for path in candidates:
        if not path:
            continue
        try:
            for line in Path(path).read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k == "DECK_HOST" and not host:
                    host = v
                elif k == "DECK_CDP_HOST" and not cdp_host:
                    cdp_host = v
                elif k == "DECK_CDP_PORT" and v:
                    try:
                        port = int(v)
                    except ValueError:
                        pass
        except OSError:
            pass
    return cdp_host or host, port
