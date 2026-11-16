"""Helpers for driving the WebSocket code over a socket pair, playing the server side."""
from __future__ import annotations

import json
import socket
import struct
import threading
from typing import Callable, List, Optional

from lib.cdp import OP_TEXT, recv_message


def frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    """An unmasked frame, as a server sends it."""
    head = bytearray([(0x80 if fin else 0) | opcode])
    n = len(payload)
    if n < 126:
        head.append(n)
    elif n < (1 << 16):
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    return bytes(head) + payload


def text(obj) -> bytes:
    return frame(OP_TEXT, json.dumps(obj).encode())


class Peer:
    """Server end of a socket pair. `script` gets each client message and returns the bytes to
    send back (or None to stay silent)."""

    def __init__(self, script: Callable[[dict], Optional[bytes]]):
        self.client, self.server = socket.socketpair()
        self.received: List[dict] = []
        self._script = script
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            while True:
                msg = json.loads(recv_message(self.server))
                self.received.append(msg)
                reply = self._script(msg)
                if reply:
                    self.server.sendall(reply)
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        for s in (self.server, self.client):
            try:
                s.close()
            except OSError:
                pass
        self._thread.join(2)
