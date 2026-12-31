import os
import unittest
from unittest import mock

from lib import cdp, scopes
from lib.guard import Refused, loopback_address


def resolving(*addresses):
    return mock.patch.object(cdp, "resolve", return_value=set(addresses))


class CheckHostTest(unittest.TestCase):
    def test_loopback_passes(self):
        with resolving("127.0.0.1", "::1"), mock.patch.dict(os.environ, {}, clear=True):
            cdp.check_host("localhost", 8080)

    def test_a_lan_address_is_refused_before_anything_is_sent(self):
        with resolving("192.168.1.20"), mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("urllib.request.urlopen") as urlopen, self.assertRaises(cdp.RemoteRefused):
            cdp.list_targets("deck.local", 8080)
        urlopen.assert_not_called()

    def test_the_websocket_is_refused_too(self):
        with resolving("10.0.0.2"), mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("socket.create_connection") as connect, self.assertRaises(cdp.RemoteRefused):
            cdp.Session.open("deck.local", 8080, {"webSocketDebuggerUrl": "ws://deck.local:8080/devtools/page/1"})
        connect.assert_not_called()

    def test_allow_lan_lets_it_through(self):
        with resolving("192.168.1.20"), mock.patch.dict(os.environ, {"DECKPROBE_ALLOW_LAN": "1"}, clear=True):
            cdp.check_host("deck.local", 8080)

    def test_a_mixed_answer_is_not_loopback(self):
        self.assertFalse(cdp.is_loopback({"127.0.0.1", "192.168.1.20"}))
        self.assertFalse(cdp.is_loopback(set()))


class StrictLoopbackTest(unittest.TestCase):
    def test_the_guarded_probe_ignores_allow_lan(self):
        with mock.patch("lib.guard.resolve", return_value={"192.168.1.20"}), \
                mock.patch.dict(os.environ, {"DECKPROBE_ALLOW_LAN": "1"}), self.assertRaises(Refused):
            loopback_address("deck.local", 8080)

    def test_scopes_ignore_allow_lan(self):
        with mock.patch("lib.scopes.resolve", return_value={"192.168.1.20"}), \
                mock.patch.dict(os.environ, {"DECKPROBE_ALLOW_LAN": "1"}), self.assertRaises(scopes.ScopeError):
            scopes.check_loopback("deck.local", 8080)


if __name__ == "__main__":
    unittest.main()
