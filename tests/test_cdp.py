import base64
import hashlib
import socket
import struct
import threading
import unittest

from lib.cdp import (
    OP_BINARY,
    OP_CLOSE,
    OP_CONT,
    OP_PING,
    OP_PONG,
    OP_TEXT,
    MessageTooLarge,
    WebSocketClosed,
    _ws_handshake,
    _ws_recv,
    _ws_send,
    recv_message,
)
from tests.support import frame


class FramesTest(unittest.TestCase):
    def setUp(self):
        self.client, self.server = socket.socketpair()
        self.client.settimeout(5)
        self.server.settimeout(5)

    def tearDown(self):
        self.client.close()
        self.server.close()

    def test_reads_exact_byte_counts_when_bytes_trickle_in(self):
        data = frame(OP_TEXT, b"x" * 70000)  # 64-bit length form

        def trickle():
            for i in range(0, len(data), 997):
                self.server.sendall(data[i:i + 997])

        t = threading.Thread(target=trickle)
        t.start()
        self.assertEqual(recv_message(self.client), b"x" * 70000)
        t.join()

    def test_uses_16_bit_lengths(self):
        self.server.sendall(frame(OP_TEXT, b"y" * 300))
        self.assertEqual(recv_message(self.client), b"y" * 300)

    def test_joins_continuation_frames(self):
        self.server.sendall(frame(OP_TEXT, b"ab", fin=False) + frame(OP_CONT, b"cd", fin=False) + frame(OP_CONT, b"ef"))
        self.assertEqual(recv_message(self.client), b"abcdef")

    def test_answers_a_ping_between_fragments(self):
        self.server.sendall(frame(OP_BINARY, b"12", fin=False) + frame(OP_PING, b"hi") + frame(OP_CONT, b"34"))
        self.assertEqual(recv_message(self.client), b"1234")
        b0, b1 = self.server.recv(2)
        self.assertEqual(b0 & 0x0F, OP_PONG)
        self.assertTrue(b1 & 0x80, "client frames are masked")
        key = self.server.recv(4)
        payload = bytes(c ^ key[i % 4] for i, c in enumerate(self.server.recv(b1 & 0x7F)))
        self.assertEqual(payload, b"hi")

    def test_ignores_pongs(self):
        self.server.sendall(frame(OP_PONG, b"") + frame(OP_TEXT, b"ok"))
        self.assertEqual(recv_message(self.client), b"ok")

    def test_close_frame_is_answered_and_raises(self):
        self.server.sendall(frame(OP_CLOSE, struct.pack(">H", 1001)))
        with self.assertRaises(WebSocketClosed):
            recv_message(self.client)
        self.assertEqual(self.server.recv(1)[0] & 0x0F, OP_CLOSE)

    def test_end_of_stream_mid_frame_raises(self):
        self.server.sendall(frame(OP_TEXT, b"abcdef")[:4])
        self.server.shutdown(socket.SHUT_WR)
        with self.assertRaises(WebSocketClosed):
            recv_message(self.client)

    def test_stops_at_the_size_limit(self):
        self.server.sendall(frame(OP_TEXT, b"z" * 2000))
        with self.assertRaises(MessageTooLarge) as caught:
            recv_message(self.client, max_bytes=1000)
        self.assertEqual(caught.exception.size, 2000)

    def test_send_masks_with_a_fresh_key(self):
        _ws_send(self.client, "hello")
        _ws_send(self.client, "hello")
        first, second = self.server.recv(11), self.server.recv(11)
        self.assertNotEqual(first[2:6], second[2:6])
        self.assertEqual(recv_message(self._pair_with(first)), b"hello")

    def _pair_with(self, data):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(data)
        return a

    def test_legacy_reader_returns_empty_after_close(self):
        self.server.sendall(frame(OP_CLOSE, b""))
        self.assertEqual(_ws_recv(self.client), "")


class HandshakeTest(unittest.TestCase):
    def serve(self, accept_for):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def run():
            conn, _ = listener.accept()
            with conn:
                head = b""
                while b"\r\n\r\n" not in head:
                    head += conn.recv(1024)
                key = next(ln.split(":", 1)[1].strip() for ln in head.decode().split("\r\n")
                           if ln.lower().startswith("sec-websocket-key"))
                conn.sendall((
                    "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept_for(key)}\r\n\r\n").encode() + frame(OP_TEXT, b"first"))
                try:
                    conn.recv(1)
                except OSError:
                    pass  # the client hangs up after a refused handshake

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return listener.getsockname()[1]

    def test_checks_the_accept_header_and_keeps_early_frames(self):
        def good(key):
            return base64.b64encode(
                hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
            ).decode()

        sock = _ws_handshake("127.0.0.1", self.serve(good), "/devtools/page/x")
        self.addCleanup(sock.close)
        self.assertEqual(recv_message(sock), b"first")

    def test_refuses_a_wrong_accept_header(self):
        with self.assertRaises(RuntimeError):
            _ws_handshake("127.0.0.1", self.serve(lambda key: "bogus"), "/devtools/page/x")


if __name__ == "__main__":
    unittest.main()
