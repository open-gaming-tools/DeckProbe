import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cli

cli.package()

from deckprobe.lib import composite, device, mask, plugin  # noqa: E402
from deckprobe.lib.remote import restart_client, state  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def detached(code):
    """A process this test does not parent, so that once killed it is reaped and gone."""
    out = subprocess.run(["sh", "-c", f'{sys.executable} -c "{code}" >/dev/null 2>&1 & echo $!'],
                         capture_output=True, text=True).stdout
    return int(out)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def end(pid):
    if alive(pid):
        os.kill(pid, signal.SIGKILL)


class SshTest(unittest.TestCase):
    def test_the_password_goes_on_standard_input_only(self):
        with mock.patch("deckprobe.lib.config.sudo_password", return_value="secret"), \
                mock.patch("subprocess.run", return_value=done()) as ran:
            device.run("systemctl stop x", "deck@host", sudo=True)
        argv, kwargs = ran.call_args
        self.assertNotIn("secret", " ".join(argv[0]))
        self.assertTrue(kwargs["input"].startswith("secret\n"))
        self.assertIn("sudo -S -p ''", argv[0][-1])

    def test_errors_leave_the_host_out(self):
        with mock.patch("subprocess.run", return_value=done(255, err="ssh: connect to host deck.lan port 22")):
            result = device.run("true", "deck@deck.lan")
        self.assertEqual(result.stderr, "ssh: connect to host <device> port 22")

    def test_a_device_must_be_named(self):
        with mock.patch.dict(os.environ, {"DECK_USER": "", "DECK_HOST": ""}), self.assertRaises(SystemExit):
            device.destination()


class TunnelDuringTest(unittest.TestCase):
    def setUp(self):
        patched = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": tempfile.mkdtemp()})
        patched.start()
        self.addCleanup(patched.stop)

    def actions(self, status_code):
        seen = []

        def tunnel(action, *rest):
            seen.append(action)
            return status_code if action == "status" else 0

        return seen, mock.patch.object(device, "tunnel", side_effect=tunnel)

    def test_a_closed_tunnel_is_opened_and_closed_again(self):
        seen, patched = self.actions(255)
        with patched, device.tunnel_during(18080, where="deck@host") as opened:
            self.assertTrue(opened)
        self.assertEqual(seen, ["status", "open", "close"])

    def test_an_open_tunnel_is_left_open(self):
        seen, patched = self.actions(0)
        with patched, device.tunnel_during(18080, where="deck@host") as opened:
            self.assertFalse(opened)
        self.assertEqual(seen, ["status"])

    def test_it_closes_on_error_too(self):
        seen, patched = self.actions(255)
        with patched, self.assertRaises(KeyError), device.tunnel_during(18080, where="deck@host"):
            raise KeyError("suite")
        self.assertEqual(seen[-1], "close")


class MaskTest(unittest.TestCase):
    def test_named_sets_expand(self):
        chosen = mask.expand(["@account", ".mine"])
        self.assertIn(".avatarHolder", chosen)
        self.assertEqual(chosen[-1], ".mine")

    def test_layout_hides_text_and_keeps_the_blacked_rule(self):
        rule = mask.rule([".a", "@layout"])
        self.assertTrue(rule.startswith(".a { filter: brightness(0)"))
        self.assertIn("color: transparent", rule)
        self.assertNotIn("@layout", rule)

    def test_also_adds_for_the_block_and_restores(self):
        with mock.patch.dict(os.environ, {"DECKPROBE_MASK_SELECTORS": ".x"}):
            with mask.also("@account"):
                self.assertIn(".avatarFrame", mask.selectors())
            self.assertEqual(mask.selectors(), [".x"])


class PluginTest(unittest.TestCase):
    host = plugin.Host("host.service", "/home/u/plugins", ["bin/helper"], "HostGlobal", "http://127.0.0.1:9/")

    def zip_with(self, *names):
        path = Path(tempfile.mkdtemp()) / "p.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name in names:
                z.writestr(name, "x")
        return path

    def test_the_folder_comes_from_the_zip(self):
        self.assertEqual(plugin.folder_name(self.zip_with("tool/plugin.json", "tool/dist/index.js")), "tool")
        for bad in (("a/x", "b/y"), ("loose.txt",)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plugin.folder_name(self.zip_with(*bad))

    def test_the_install_keeps_owners_and_starts_the_service_on_failure(self):
        script = plugin.install_script(self.host, "tool", "/home/u/.cache/deckprobe/kept/tool")
        lines = script.splitlines()
        stop = lines.index("systemctl stop host.service")
        self.assertLess(stop, lines.index("trap 'systemctl start host.service' EXIT"))
        self.assertIn("cp -a /home/u/plugins/tool /home/u/.cache/deckprobe/kept/tool", script)
        self.assertIn("chown root:root /home/u/plugins/tool/bin/helper", lines)
        self.assertNotIn("chown root:root /home/u/plugins/tool", lines)
        self.assertEqual(lines[-1], "systemctl is-active host.service")

    def stopped(self, group, *pids):
        """Runs the stop on a fake control group holding `pids`; the exit code and what is still alive."""
        root = Path(tempfile.mkdtemp())
        (root / "bin").mkdir()
        (root / "bin/systemctl").write_text(f'#!/bin/sh\n[ "$1" = show ] && echo "{group}"\nexit 0\n')
        (root / "bin/systemctl").chmod(0o755)
        for folder in ("", group):
            (root / f"cg{folder}").mkdir(parents=True, exist_ok=True)
            (root / f"cg{folder}/cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
        with mock.patch.object(plugin, "CGROUPS", str(root / "cg")):
            lines = plugin.install_script(self.host, "tool", "/k/tool").splitlines()
        script = "\n".join(lines[:lines.index("trap 'systemctl start host.service' EXIT")])
        env = dict(os.environ, PATH=f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}")
        code = subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode
        return code, [pid for pid in pids if alive(pid)]

    def started(self, code="import time; time.sleep(60)"):
        pid = detached(code)
        self.addCleanup(end, pid)
        return pid

    def test_the_stop_ends_what_the_service_left_running(self):
        stubborn = self.started("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)")
        self.assertEqual(self.stopped("/system.slice/host.service", self.started(), stubborn), (0, []))

    def test_without_a_group_the_stop_ends_nothing_else(self):
        pid = self.started()
        self.assertEqual(self.stopped("", pid), (0, [pid]))

    def test_a_dot_is_the_folder_itself(self):
        host = plugin.Host("host.service", "/home/u/plugins", ["."])
        lines = plugin.install_script(host, "tool", "/k/tool").splitlines()
        self.assertIn("chown root:root /home/u/plugins/tool", lines)

    def test_a_restore_without_a_kept_folder_stops_nothing(self):
        script = plugin.restore_script(self.host, "tool", "/k/tool")
        self.assertLess(script.index("nothing kept"), script.index("systemctl stop"))

    def copy_lines(self, script):
        lines = script.splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith("rsync "))
        return "\n".join(["set -e", *lines[start:start + 2]])

    def mirrored(self, script, source, installed):
        for folder, text in ((source, "new"), (installed, "old")):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "package.json").write_text(text)
            os.utime(folder / "package.json", (1_000_000_000, 1_000_000_000))
        (installed / "left.js").write_text("x")
        subprocess.run(["sh", "-c", self.copy_lines(script)], check=True)
        return {path.name: path.read_text() for path in installed.iterdir()}

    @unittest.skipUnless(shutil.which("rsync"), "rsync is not installed")
    def test_a_file_with_the_same_size_and_time_is_replaced(self):
        root = Path(tempfile.mkdtemp())
        host = plugin.Host("host.service", str(root / "plugins"))
        with mock.patch.object(plugin, "INBOX", str(root / "inbox")):
            install = plugin.install_script(host, "tool", str(root / "kept/tool"))
        restore = plugin.restore_script(host, "tool", str(root / "kept/tool"))
        for script, source in ((install, "inbox/unpacked/tool"), (restore, "kept/tool")):
            with self.subTest(source=source):
                found = self.mirrored(script, root / source, root / "plugins/tool")
                self.assertEqual(found, {"package.json": "new"})

    @unittest.skipUnless(shutil.which("rsync"), "rsync is not installed")
    def test_a_copy_that_does_not_match_fails(self):
        root = Path(tempfile.mkdtemp())
        host = plugin.Host("host.service", str(root / "plugins"))
        script = self.copy_lines(plugin.restore_script(host, "tool", str(root / "kept/tool")))
        (root / "kept/tool").mkdir(parents=True)
        (root / "kept/tool/package.json").write_text("new")
        fake = root / "bin"
        fake.mkdir()
        (fake / "rsync").write_text("#!/bin/sh\nexit 0\n")
        (fake / "rsync").chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}{os.pathsep}{os.environ['PATH']}")
        (root / "plugins/tool").mkdir(parents=True)
        done = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr.strip()), (5, "the plugin folder does not match"))

    def test_when_the_host_counts_as_loaded(self):
        before = {"global": True, "origin": 1.0, "now": 50.0, "latestFetch": 10.0}
        same = dict(before, latestFetch=20.0)
        self.assertIsNone(plugin.loaded(None, before, self.host))
        self.assertIsNone(plugin.loaded(same, before, self.host))
        self.assertEqual(plugin.loaded(dict(before, origin=2.0), before, self.host), "new context")
        self.assertEqual(plugin.loaded(dict(same, latestFetch=60.0), before, self.host), "host fetch")
        self.assertEqual(plugin.loaded(before, dict(before, **{"global": False}), self.host), "global appeared")
        self.assertIsNone(plugin.loaded(dict(before, origin=2.0, **{"global": False}), before, self.host))

    def kept_on_device(self, seconds):
        """A device whose kept folder dates from `seconds`, or holds none when empty; its commands."""
        sent = []

        def checked(command, where="", sudo=False, stdin=""):
            sent.append((command, sudo))
            if command.startswith("[ ! -d"):
                return seconds
            return "active" if sudo else "/home/u"

        patches = [mock.patch.object(device, "checked", side_effect=checked),
                   mock.patch.object(device, "copy"),
                   mock.patch.object(plugin, "refuse_with_a_game"),
                   mock.patch.object(plugin, "mark", return_value=None),
                   mock.patch.object(plugin, "loaded_again", return_value={})]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return sent

    def test_an_install_stops_on_a_folder_kept_earlier(self):
        sent = self.kept_on_device("1798104600")
        with self.assertRaises(RuntimeError) as refused:
            plugin.install(self.zip_with("tool/plugin.json"), self.host)
        message = str(refused.exception)
        for part in ("since 2026-12-24T09:30:00Z", "--kept replace", "--kept reuse"):
            self.assertIn(part, message)
        device.copy.assert_not_called()
        self.assertFalse(any(sudo for _, sudo in sent), "nothing as root")

    def test_an_install_goes_on_with_a_choice_or_nothing_kept(self):
        for seconds, choice in (("1798104600", "replace"), ("1798104600", "reuse"), ("", "")):
            with self.subTest(choice=choice):
                sent = self.kept_on_device(seconds)
                result = plugin.install(self.zip_with("tool/plugin.json"), self.host, kept_choice=choice)
                script = next(command for command, sudo in sent if sudo)
                self.assertEqual("rm -rf /home/u/.cache/deckprobe/kept/tool" in script, choice == "replace")
                self.assertEqual(result["keptSince"], "2026-12-24T09:30:00Z" if seconds else None)

    def kept_after(self, replace):
        root = Path(tempfile.mkdtemp())
        for folder, text in (("plugins/tool", "now"), ("kept/tool", "earlier")):
            (root / folder).mkdir(parents=True)
            (root / folder / "package.json").write_text(text)
        host = plugin.Host("host.service", str(root / "plugins"))
        lines = plugin.install_script(host, "tool", str(root / "kept/tool"), replace).splitlines()
        keep = next(line for line in lines if line.startswith("if [ -d"))
        subprocess.run(["sh", "-c", keep], check=True)
        return (root / "kept/tool/package.json").read_text()

    def test_replace_keeps_the_folder_installed_now(self):
        self.assertEqual(self.kept_after(replace=True), "now")
        self.assertEqual(self.kept_after(replace=False), "earlier")

    def test_the_restore_says_when_its_folder_was_kept(self):
        self.kept_on_device("1798104600")
        result = plugin.restore("tool", self.host)
        self.assertEqual(result["keptSince"], "2026-12-24T09:30:00Z")

    def test_it_gives_up_at_the_timeout(self):
        with mock.patch.object(plugin, "mark", return_value=None):
            result = plugin.loaded_again(None, self.host, 0)
        self.assertEqual((result["loaded"], result["signal"]), (False, None))


class CompositeTest(unittest.TestCase):
    def test_the_request_removes_its_property(self):
        script = composite.request_script("/tmp/f")
        self.assertIn(f"-set {composite.PROPERTY} 2", script)
        self.assertIn(f"-remove {composite.PROPERTY}", script)

    def test_masks_come_off_and_the_device_file_goes(self):
        session = mock.Mock()
        calls = []
        with mock.patch.object(composite.run, "connect", return_value=session), \
                mock.patch.object(composite.device, "checked", side_effect=lambda *a, **k: calls.append("shot")), \
                mock.patch.object(composite.device, "copy"), \
                mock.patch.object(composite.device, "run", side_effect=lambda c, w: calls.append(c)), \
                mock.patch.object(composite.time, "sleep"):
            composite.capture(Path(tempfile.mkdtemp()) / "s.png", ["bp"], [".a"], "deck@host")
        expressions = [c.args[0] for c in session.evaluate.call_args_list]
        self.assertIn("appendChild", expressions[0])
        self.assertIn("remove()", expressions[1])
        self.assertTrue(calls[-1].startswith("rm -rf /tmp/deckprobe-composite-"))


class StateTest(unittest.TestCase):
    def test_reads_a_client_and_plugin_folders(self):
        home = Path(tempfile.mkdtemp())
        (home / "Steam/package").mkdir(parents=True)
        (home / "Steam/package/steam_client_x.manifest").write_text('"x"\n{\n\t"version"\t\t"123"\n}\n')
        (home / "plugins/tool/dist").mkdir(parents=True)
        (home / "plugins/tool/package.json").write_text('{"version": "1.2.0"}')
        (home / "plugins/tool/dist/index.js").write_text("1")
        script = (ROOT / "lib/remote/state.py").read_text()
        out = subprocess.run([sys.executable, "-I", "-", "--steam", str(home / "Steam"), "--plugins-dir",
                              str(home / "plugins"), "--plugin", "tool", "--plugin", "gone", "--count",
                              str(home / "plugins/*")], input=script, capture_output=True, text=True, check=True)
        found = json.loads(out.stdout)
        self.assertEqual(found["client"]["channel"], "stable")
        self.assertEqual(found["client"]["manifests"], {"steam_client_x.manifest": "123"})
        self.assertEqual(found["plugins"]["folders"], 1)
        self.assertEqual(found["plugins"]["named"]["tool"]["version"], "1.2.0")
        self.assertIsNone(found["plugins"]["named"]["gone"])
        self.assertEqual(list(found["counts"].values()), [1])

    def test_the_tree_digest_follows_content(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "a").write_text("1")
        first = state.tree_digest(folder)
        (folder / "a").write_text("2")
        self.assertNotEqual(first, state.tree_digest(folder))


class RestartClientTest(unittest.TestCase):
    def test_settled_needs_one_shared_context_and_quiet(self):
        four = [("page", "SharedJSContext"), ("page", "a"), ("page", "b"), ("page", "c")]
        self.assertTrue(restart_client.settled(four, 12, 25))
        self.assertFalse(restart_client.settled(four, 11, 30))
        self.assertFalse(restart_client.settled(four[1:] + [("page", "d")], 20, 30))
        self.assertFalse(restart_client.settled(None, 20, 30))

    def test_how_long_the_unit_has_been_active(self):
        entered = str(int((time.monotonic() - 5) * 1e6))
        with mock.patch("subprocess.run", return_value=done(out=entered + "\n")):
            self.assertAlmostEqual(restart_client.active_for("u"), 5, delta=1)
        with mock.patch("subprocess.run", return_value=done(out="0\n")):
            self.assertIsNone(restart_client.active_for("u"))

    def restart(self, age, *argv):
        with mock.patch.object(restart_client, "active_for", return_value=age), \
                mock.patch.object(restart_client, "settle", return_value=True), \
                mock.patch.object(restart_client, "remove_orphans", return_value=(0, 0.0)), \
                mock.patch.object(restart_client, "used_percent", return_value=1.0), \
                mock.patch("subprocess.run", return_value=done()) as ran, redirect_stdout(io.StringIO()) as out:
            code = restart_client.main(["--unit", "u", *argv])
        return code, ran.call_count, json.loads(out.getvalue().splitlines()[0])["event"]

    def test_a_unit_active_for_less_than_the_window_is_refused(self):
        self.assertEqual(self.restart(restart_client.RECENT_S - 1), (2, 0, "refused"))

    def test_force_restarts_it_anyway(self):
        self.assertEqual(self.restart(1.0, "--force"), (0, 1, "before"))

    def test_an_older_or_unknown_start_restarts(self):
        for age in (restart_client.RECENT_S, None):
            with self.subTest(age=age):
                self.assertEqual(self.restart(age), (0, 1, "before"))

    def test_only_unmapped_older_segments_go(self):
        shm, proc = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        uid = os.getuid()
        for name in ("old", "mapped", "new"):
            (shm / f"u{uid}-Shm_{name.encode().hex()}").write_bytes(b"x" * 10)
        (proc / "42").mkdir()
        (proc / "42/maps").write_text(f"7f00 rw-s /dev/shm/u{uid}-Shm_{b'mapped'.hex()}\n")
        cutoff = time.time() + 1
        os.utime(shm / f"u{uid}-Shm_{b'new'.hex()}", (cutoff + 5, cutoff + 5))
        removed, _ = restart_client.remove_orphans(cutoff, folder=str(shm), proc=str(proc))
        self.assertEqual(removed, 1)
        self.assertEqual(sorted(p.name for p in shm.iterdir()),
                         sorted(f"u{uid}-Shm_{n.encode().hex()}" for n in ("mapped", "new")))


class ActionsTest(unittest.TestCase):
    def test_labels_come_from_every_catalog(self):
        from deckprobe.uitests.lib import actions

        folder = Path(tempfile.mkdtemp())
        (folder / "en.json").write_text(json.dumps({"save": "Save"}))
        (folder / "pt-BR.json").write_text(json.dumps({"save": "Salvar", "other": "Outro"}))
        with mock.patch.dict(os.environ, {"DECKPROBE_TEXTS_DIRS": str(folder)}):
            self.assertEqual(actions.labels("save"), ["Salvar", "Save"])
            self.assertEqual(actions.labels("missing"), [])
            actions.assert_label("click SALVAR here", "save")
            with self.assertRaises(AssertionError):
                actions.assert_label("nothing", "save")


if __name__ == "__main__":
    unittest.main()
