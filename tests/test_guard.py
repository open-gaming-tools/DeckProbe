import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from lib import guard
from lib.guard import LEVELS, NEVER, Refused, SessionLock, check_message

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(**extra):
    return {"expression": "document.title", "returnByValue": True, "silent": True, "timeout": 1000, **extra}


def listing(**extra):
    return {
        "objectId": "1.2.3",
        "ownProperties": True,
        "accessorPropertiesOnly": False,
        "generatePreview": False,
        **extra,
    }


class AllowlistTest(unittest.TestCase):
    def test_n0_allows_a_read_by_value(self):
        check_message("N0", "Runtime.evaluate", read())

    def test_n0_refuses_everything_else(self):
        for method in ("Runtime.enable", "Inspector.enable", "Runtime.callFunctionOn", "Runtime.addBinding",
                       "Page.captureScreenshot", "DOM.getDocument"):
            with self.subTest(method=method), self.assertRaisesRegex(Refused, "not allowed at N0"):
                check_message("N0", method, {})

    def test_n0_read_shape(self):
        for params in (read(returnByValue=False), read(silent=False), read(awaitPromise=True),
                       read(objectGroup="deckprobe"), {k: v for k, v in read().items() if k != "timeout"},
                       {k: v for k, v in read().items() if k != "silent"}):
            with self.subTest(params=params), self.assertRaises(Refused):
                check_message("N0", "Runtime.evaluate", params)

    def test_timeout_goes_up_to_five_seconds(self):
        check_message("N0", "Runtime.evaluate", read(timeout=5000))
        for timeout in (0, 5001, 1.5, True, "1000"):
            with self.subTest(timeout=timeout), self.assertRaises(Refused):
                check_message("N0", "Runtime.evaluate", read(timeout=timeout))

    def test_unlisted_parameters_are_refused_at_every_level(self):
        for level in LEVELS:
            for param in ("includeCommandLineAPI", "userGesture", "contextId", "throwOnSideEffect"):
                with self.subTest(level=level, param=param), self.assertRaisesRegex(Refused, param):
                    check_message(level, "Runtime.evaluate", read(**{param: True}))

    def test_n1_adds_observation(self):
        check_message("N1", "Runtime.enable", {})
        check_message("N1", "Runtime.disable", {})
        check_message("N1", "Inspector.enable", {})
        check_message("N1", "Runtime.evaluate", read(awaitPromise=True))
        check_message("N1", "Runtime.evaluate", read(returnByValue=False, objectGroup="deckprobe"))
        check_message("N1", "Runtime.callFunctionOn", {
            "objectId": "1.2.3", "functionDeclaration": "function () {}", "returnByValue": True, "silent": True})
        check_message("N1", "Runtime.releaseObjectGroup", {"objectGroup": "deckprobe"})

    def test_n1_keeps_objects_only_in_its_group(self):
        for params in (read(returnByValue=False), read(returnByValue=False, objectGroup="other")):
            with self.subTest(params=params), self.assertRaises(Refused):
                check_message("N1", "Runtime.evaluate", params)
        with self.assertRaises(Refused):
            check_message("N1", "Runtime.releaseObjectGroup", {"objectGroup": "other"})
        with self.assertRaises(Refused):
            check_message("N1", "Runtime.callFunctionOn", {
                "objectId": "1.2.3", "functionDeclaration": "function () {}", "returnByValue": False, "silent": True})

    def test_n1_lists_properties_with_fixed_parameters(self):
        for level in ("N1", "N2", "N3"):
            check_message(level, "Runtime.getProperties", listing())
        with self.assertRaisesRegex(Refused, "not allowed at N0"):
            check_message("N0", "Runtime.getProperties", listing())

    def test_property_listing_shape(self):
        for params in (
            listing(ownProperties=False),
            listing(accessorPropertiesOnly=True),
            listing(generatePreview=True),
            listing(ownProperties=1),
            listing(generatePreview=None),
            listing(objectId=""),
            {k: v for k, v in listing().items() if k != "generatePreview"},
            {k: v for k, v in listing().items() if k != "accessorPropertiesOnly"},
            {k: v for k, v in listing().items() if k != "objectId"},
        ):
            with self.subTest(params=params), self.assertRaises(Refused):
                check_message("N1", "Runtime.getProperties", params)
        for param in ("nonIndexedPropertiesOnly", "objectGroup"):
            with self.subTest(param=param), self.assertRaisesRegex(Refused, param):
                check_message("N1", "Runtime.getProperties", listing(**{param: True}))

    def test_arguments_by_value_or_by_reference(self):
        call = {"objectId": "1.2.3", "functionDeclaration": "function () {}", "returnByValue": True, "silent": True}
        check_message("N1", "Runtime.callFunctionOn", dict(call, arguments=[{"objectId": "1.2.4"}, {"value": 5}]))
        for arguments in ([{"objectId": ""}], [{"objectId": 7}], [{"unserializableValue": "NaN"}],
                          [{"value": 1, "objectId": "1.2.4"}], [5], {"objectId": "1.2.4"}):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(Refused, "each argument"):
                check_message("N1", "Runtime.callFunctionOn", dict(call, arguments=arguments))

    def test_bindings_start_at_n2_with_the_scratch_prefix(self):
        with self.assertRaises(Refused):
            check_message("N1", "Runtime.addBinding", {"name": "__deckprobe_b"})
        check_message("N2", "Runtime.addBinding", {"name": "__deckprobe_b"})
        check_message("N2", "Runtime.removeBinding", {"name": "__deckprobe_b"})
        with self.assertRaises(Refused):
            check_message("N2", "Runtime.addBinding", {"name": "steamBinding"})

    def test_the_earlier_binding_prefix_still_works(self):
        check_message("N2", "Runtime.addBinding", {"name": "__shProbe_b"})

    def test_n3_adds_nothing_to_n2(self):
        self.assertEqual(guard.ALLOWED["N3"], guard.ALLOWED["N2"])

    def test_unknown_level(self):
        with self.assertRaises(Refused):
            check_message("N4", "Runtime.evaluate", read())


class NeverTest(unittest.TestCase):
    def test_refused_at_every_level_before_the_allowlist(self):
        methods = [n for n in NEVER if not n.endswith(".")] + [
            "Debugger.enable", "Debugger.pause", "Debugger.setBreakpointByUrl", "Emulation.setDeviceMetricsOverride",
            "Input.dispatchKeyEvent", "Input.dispatchMouseEvent"]
        for level in LEVELS:
            for method in methods:
                with self.subTest(level=level, method=method), self.assertRaisesRegex(Refused, "never allowed"):
                    check_message(level, method, {})

    def test_the_list_holds_every_name(self):
        for name in ("Page.reload", "Page.navigate", "Page.close", "Page.addScriptToEvaluateOnNewDocument",
                     "Target.closeTarget", "Target.setAutoAttach", "Runtime.runIfWaitingForDebugger",
                     "Browser.close", "Debugger.", "Emulation.", "Input."):
            self.assertIn(name, NEVER)

    def test_a_domain_prefix_needs_the_dot(self):
        self.assertTrue(guard.is_never("Input.insertText"))
        self.assertFalse(guard.is_never("InputMethod.x"))

    def test_http_paths(self):
        guard.check_http_path("/json/version")
        guard.check_http_path("/json/list")
        for path in ("/json", "/json/new?about:blank", "/json/close/ABC", "/json/activate/ABC", "/json/protocol"):
            with self.subTest(path=path), self.assertRaises(Refused):
                guard.check_http_path(path)


class LoopbackTest(unittest.TestCase):
    def test_loopback_addresses(self):
        self.assertEqual(guard.loopback_address("127.0.0.1", 8080), "127.0.0.1")
        self.assertEqual(guard.loopback_address("http://127.0.0.1", 8080), "127.0.0.1")
        self.assertEqual(guard.loopback_address("[::1]", 8080), "::1")
        self.assertEqual(guard.loopback_address("::1", 8080), "::1")

    def test_other_addresses_are_refused(self):
        for host in ("192.168.1.42", "10.0.0.7", "0.0.0.0", "127.0.0.2", "::ffff:127.0.0.1"):
            with self.subTest(host=host), self.assertRaisesRegex(Refused, "only talks to"):
                guard.loopback_address(host, 8080)

    def test_a_name_must_resolve_only_to_loopback(self):
        mixed = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 8080)),
                 (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.42", 8080))]
        with mock.patch("socket.getaddrinfo", return_value=mixed), self.assertRaises(Refused):
            guard.loopback_address("steamdeck", 8080)
        with mock.patch("socket.getaddrinfo", return_value=mixed[:1]):
            self.assertEqual(guard.loopback_address("tunnel", 8080), "127.0.0.1")

    def test_an_unknown_name_is_refused(self):
        with mock.patch("socket.getaddrinfo", side_effect=socket.gaierror("no such host")), self.assertRaises(Refused):
            guard.loopback_address("steamdeck.local", 8080)


class LockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_one_session_per_port(self):
        with SessionLock(9222, self.dir.name):
            with self.assertRaisesRegex(Refused, f"pid {os.getpid()}"):
                with SessionLock(9222, self.dir.name):
                    pass
            with SessionLock(9223, self.dir.name):
                pass
        with SessionLock(9222, self.dir.name):
            pass

    def test_held_by_another_process(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from lib.guard import SessionLock\n"
                "with SessionLock(9222, sys.argv[2]):\n    print('held', flush=True); time.sleep(30)\n")
        holder = subprocess.Popen([sys.executable, "-I", "-c", code, HERE, self.dir.name],
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            with self.assertRaisesRegex(Refused, "another probe session"):
                with SessionLock(9222, self.dir.name):
                    pass
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        with SessionLock(9222, self.dir.name):
            pass

    def test_lock_dir_from_the_environment(self):
        with mock.patch.dict(os.environ, {"DECKPROBE_LOCK_DIR": self.dir.name}):
            self.assertEqual(SessionLock(8080).path, os.path.join(self.dir.name, "deckprobe-8080.lock"))


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def targets(*titles):
    return [{"id": str(i), "type": "page", "title": t, "url": f"https://example/{i}"} for i, t in enumerate(titles)]


class SettleTest(unittest.TestCase):
    def test_takes_the_list_once_it_holds_for_ten_seconds(self):
        clock = FakeClock()
        listings = []

        def list_targets():
            listings.append(clock.now)
            return targets("SharedJSContext") if clock.now < 3 else targets("SharedJSContext", "QuickAccess")

        result = guard.settled_targets(list_targets, clock=clock, sleep=clock.sleep)
        self.assertEqual(len(result), 2)
        self.assertEqual(clock.now, 13)
        self.assertTrue(all(s >= 1.0 for s in clock.sleeps), "never lists more than once a second")

    def test_a_list_that_keeps_changing_is_refused(self):
        clock = FakeClock()

        def list_targets():
            return targets(*["SharedJSContext"] * (1 + int(clock.now) % 2))

        with self.assertRaisesRegex(Refused, "did not stay unchanged"):
            guard.settled_targets(list_targets, give_up=30, clock=clock, sleep=clock.sleep)

    def test_title_and_url_changes_count(self):
        base = targets("SharedJSContext")
        moved = [dict(base[0], url="https://example/other")]
        self.assertNotEqual(guard.target_key(base), guard.target_key(moved))
        self.assertEqual(guard.target_key(base), guard.target_key([dict(base[0], webSocketDebuggerUrl="x")]))

    def test_exactly_one_shared_context(self):
        self.assertEqual(guard.shared_context(targets("Steam", "SharedJSContext"))["id"], "1")
        for listing in (targets("Steam"), targets("SharedJSContext", "SharedJSContext")):
            with self.subTest(listing=listing), self.assertRaisesRegex(Refused, "exactly one"):
                guard.shared_context(listing)
        self.assertEqual(guard.shared_context(targets("Other"), title="Other")["id"], "0")


class LockFileTest(unittest.TestCase):
    def test_a_link_in_place_of_the_lock_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "precious")
            with open(target, "w") as f:
                f.write("keep me")
            os.symlink(target, os.path.join(folder, "deckprobe-9222.lock"))
            with self.assertRaisesRegex(Refused, "cannot open the lock"):
                with SessionLock(9222, folder):
                    pass
            with open(target) as f:
                self.assertEqual(f.read(), "keep me")

    def test_the_default_folder_is_the_users_temp(self):
        with mock.patch.dict(os.environ, {"DECKPROBE_LOCK_DIR": ""}):
            self.assertEqual(os.path.dirname(SessionLock(8080).path), tempfile.gettempdir())


class ExclusiveProcessTest(unittest.TestCase):
    def pgrep(self, stdout):
        found = subprocess.CompletedProcess([], 0 if stdout else 1, stdout=stdout, stderr="")
        return mock.patch("subprocess.run", return_value=found)

    def test_refuses_while_the_named_process_runs(self):
        with mock.patch("shutil.which", return_value="/usr/bin/pgrep"), self.pgrep("4242\n") as run, \
                mock.patch.dict(os.environ, {"DECKPROBE_EXCLUSIVE_PROCESS": "editor"}):
            with self.assertRaisesRegex(Refused, "4242"):
                guard.check_exclusive()
        self.assertEqual(run.call_args.args[0], ["pgrep", "-x", "editor"])

    def test_no_name_means_no_check(self):
        env = {"DECKPROBE_EXCLUSIVE_PROCESS": "", "DECKPROBE_HUB_PROCESS": ""}
        with mock.patch.dict(os.environ, env), self.pgrep("4242\n") as run:
            guard.check_exclusive()
        run.assert_not_called()

    def test_the_earlier_variable_still_works(self):
        env = {"DECKPROBE_EXCLUSIVE_PROCESS": "", "DECKPROBE_HUB_PROCESS": "editor"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(guard.exclusive_process(), "editor")


if __name__ == "__main__":
    unittest.main()
