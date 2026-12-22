"""The CDP client: target listing, WebSocket frames and a session with `call()` and `evaluate()`.

Standard library only and self-contained, so the file also runs on its own on a device.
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
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_PORT = 8080
LOOPBACK = ("127.0.0.1", "::1")

# Short names for the targets most work happens in.
ALIASES = {
    "bp": lambda t: "Big Picture" in t.get("title", ""),
    "qam": lambda t: t.get("title", "").startswith("QuickAccess"),
    "sjc": lambda t: t.get("title") == "SharedJSContext",
    "mainmenu": lambda t: t.get("title", "").startswith("MainMenu"),
}


class RemoteRefused(ConnectionRefusedError):
    """The host is not loopback and DECKPROBE_ALLOW_LAN is not set; nothing was sent."""


def _normalize_host(host: str) -> str:
    for prefix in ("http://", "https://", "ws://", "wss://"):
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def resolve(host: str, port: int) -> set:
    name = _normalize_host(host).strip("[]")
    return {info[4][0] for info in socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)}


def is_loopback(addresses: set) -> bool:
    return bool(addresses) and addresses <= set(LOOPBACK)


def check_host(host: str, port: int) -> None:
    """Refuse a host outside loopback unless DECKPROBE_ALLOW_LAN=1: the debugger port gives full
    control of the client, so it is reached through an SSH tunnel."""
    if is_loopback(resolve(host, port)):
        return
    if os.environ.get("DECKPROBE_ALLOW_LAN") != "1":
        raise RemoteRefused(f"{host} is not loopback; reach the device through an SSH tunnel, or pass --allow-lan")


def list_targets(host: str, port: int, timeout: float = 5.0) -> List[Dict[str, Any]]:
    check_host(host, port)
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


def pick_target(targets: List[Dict[str, Any]], spec: str) -> Optional[Dict[str, Any]]:
    """An alias, an exact id, an id prefix or a piece of the title, in that order."""
    if spec in ALIASES:
        return next((t for t in targets if ALIASES[spec](t)), None)
    exact = next((t for t in targets if t.get("id") == spec), None)
    prefix = next((t for t in targets if t.get("id", "").lower().startswith(spec.lower())), None)
    return exact or prefix or find_target(targets, spec)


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
    check_host(host, port)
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
        _check_upgrade(_read_head(sock), key)
    except BaseException:
        sock.close()
        raise
    return sock


def _read_head(sock: socket.socket) -> bytes:
    # One byte at a time, so any frame sent right after the headers stays in the socket.
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            raise RuntimeError("WebSocket handshake aborted")
        head += chunk
        if len(head) > 16384:
            raise RuntimeError("WebSocket handshake reply too long")
    return head


def _check_upgrade(head: bytes, key: str) -> None:
    lines = head.decode("latin-1").split("\r\n")
    if len(lines[0].split()) < 2 or lines[0].split()[1] != "101":
        raise RuntimeError(f"WebSocket handshake refused: {lines[0]}")
    accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
    headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
    if headers.get("sec-websocket-accept") != accept:
        raise RuntimeError("WebSocket handshake: wrong Sec-WebSocket-Accept")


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


def _frame_head(sock: socket.socket) -> Tuple[bool, int, int, bytes]:
    """FIN, opcode, payload length and masking key of the next frame."""
    b0, b1 = _recv_exact(sock, 2)
    length = b1 & 0x7F
    if length == 126:
        length = struct.unpack(">H", _recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _recv_exact(sock, 8))[0]
    key = _recv_exact(sock, 4) if b1 & 0x80 else b""
    return bool(b0 & 0x80), b0 & 0x0F, length, key


def _payload(sock: socket.socket, length: int, key: bytes) -> bytes:
    data = _recv_exact(sock, length)
    return _mask(data, key) if key else data


def _control(sock: socket.socket, opcode: int, length: int, key: bytes) -> None:
    """Answer a ping, or raise WebSocketClosed on a close frame."""
    if length > 125:
        raise WebSocketClosed(f"control frame of {length} bytes")
    payload = _payload(sock, length, key)
    if opcode == OP_PING:
        _ws_send_frame(sock, OP_PONG, payload)
    elif opcode == OP_CLOSE:
        try:
            _ws_send_frame(sock, OP_CLOSE, payload[:2])
        except OSError:
            pass
        code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
        raise WebSocketClosed(f"peer closed the WebSocket (code {code})")


def _grown(size: int, length: int, max_bytes: Optional[int]) -> int:
    if max_bytes is not None and size + length > max_bytes:
        raise MessageTooLarge(size + length, max_bytes)
    return size + length


def recv_message(sock: socket.socket, max_bytes: Optional[int] = None) -> bytes:
    """Read one whole data message: answers pings, joins continuation frames, raises
    WebSocketClosed on a close frame or end of stream and MessageTooLarge past `max_bytes`."""
    parts: List[bytes] = []
    size = 0
    while True:
        fin, opcode, length, key = _frame_head(sock)
        if opcode >= OP_CLOSE:
            _control(sock, opcode, length, key)
            continue
        if opcode not in (OP_CONT, OP_TEXT, OP_BINARY):
            raise WebSocketClosed(f"unknown opcode {opcode:#x}")
        size = _grown(size, length, max_bytes)
        parts.append(_payload(sock, length, key))
        if fin:
            return b"".join(parts)


def _ws_recv(sock: socket.socket) -> str:
    """Legacy reader: one text message, or "" once the peer has closed."""
    try:
        return recv_message(sock).decode("utf-8", errors="replace")
    except WebSocketClosed:
        return ""


def _parse(raw: bytes) -> Dict[str, Any]:
    try:
        msg = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {}
    return msg if isinstance(msg, dict) else {}


def _reply(method: str, msg: Dict[str, Any]) -> Dict[str, Any]:
    if "error" in msg:
        raise RuntimeError(f"CDP error on {method}: {msg['error']}")
    return msg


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

    def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> int:
        """Send without reading the reply; returns the message id."""
        msg_id = self.next_id
        self.next_id += 1
        payload = {"id": msg_id, "method": method}
        if params:
            payload["params"] = params
        _ws_send(self.sock, json.dumps(payload))
        return msg_id

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 8.0,
             max_bytes: Optional[int] = None) -> Dict[str, Any]:
        # The handshake left a 15 s socket timeout, which would cut a longer call short.
        self.sock.settimeout(max(timeout + 5.0, 15.0))
        msg_id = self.send(method, params)
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = _parse(recv_message(self.sock, max_bytes))
            if msg.get("id") == msg_id:
                return _reply(method, msg)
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
        return base64.b64decode(msg.get("result", {}).get("data", ""))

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
