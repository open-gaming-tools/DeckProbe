import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cli
from lib.compare import compare

ROOT = Path(__file__).resolve().parent.parent
cli.package()


def parse(*argv):
    return cli.parser().parse_args(argv)


class EarlierNamesTest(unittest.TestCase):
    def test_probe_still_takes_a_reads_file(self):
        args = parse("probe", "reads.json", "--run-dir", "out", "--level", "N1")
        self.assertEqual((args.reads, args.run_dir, args.level), ("reads.json", "out", "N1"))

    def test_screenshot_hands_its_arguments_over_untouched(self):
        with mock.patch("deckprobe.screenshots.run.main", return_value=0) as main:
            self.assertEqual(cli.forwarded(["screenshot", "--list", "--only", "a"]), 0)
        main.assert_called_once_with(["--list", "--only", "a"])

    def test_other_commands_are_parsed(self):
        self.assertIsNone(cli.forwarded(["explore", "members"]))


class CommandsTest(unittest.TestCase):
    def test_each_group_has_its_commands(self):
        self.assertEqual(parse("device", "tunnel", "open").action, "open")
        self.assertEqual(parse("device", "plugin", "install", "p.zip").source, "p.zip")
        self.assertEqual(parse("device", "state", "--plugin", "a", "--plugin", "b").plugin, ["a", "b"])
        self.assertEqual(parse("capture", "composite", "s.png", "--mask", "@account").mask, ["@account"])
        self.assertEqual(parse("device", "ssh", "--sudo", "systemctl", "is-active", "x").command,
                         ["systemctl", "is-active", "x"])

    def test_ui_suites_can_ask_for_the_tunnel(self):
        from deckprobe.uitests import run

        self.assertTrue(run.parser().parse_args(["--tunnel"]).tunnel)
        self.assertFalse(run.parser().parse_args([]).tunnel)

    def test_state_passes_only_what_was_given(self):
        from deckprobe.commands import device

        args = parse("device", "state", "--plugin", "a", "--count", "/tmp/x*")
        args.plugins_dir, args.service = "/p", ""
        self.assertEqual(device.state_args(args), ["--plugins-dir", "/p", "--plugin", "a", "--count", "/tmp/x*"])
        self.assertEqual(parse("explore", "members").path, "SteamClient")
        self.assertEqual(parse("run", "probe/smoke", "--arg", "a=1").arg, ["a=1"])
        self.assertEqual(parse("measure", "perf", "--runs", "5").runs, 5)

    def test_restart_quotes_the_unit_and_passes_force(self):
        from deckprobe.commands import device
        from deckprobe.lib.device import script_line

        plain = parse("device", "restart-client")
        forced = parse("device", "restart-client", "--unit", "my client;x", "--force")
        self.assertEqual(script_line(*device.restart_args(plain)), "python3 -I - --unit steam-launcher.service")
        self.assertEqual(script_line(*device.restart_args(forced)), "python3 -I - --unit 'my client;x' --force")

    def test_allow_lan_is_set_for_the_command(self):
        with mock.patch.dict(os.environ, {}, clear=False), redirect_stdout(io.StringIO()):
            os.environ.pop("DECKPROBE_ALLOW_LAN", None)
            cli.main(["--allow-lan", "run", "--list"])
            self.assertEqual(os.environ.get("DECKPROBE_ALLOW_LAN"), "1")

    def test_the_tunnel_command(self):
        from deckprobe.lib import device

        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": tempfile.mkdtemp()}):
            opened = device.tunnel_command("open", "deck@host", 18080, 8080)
            closed = device.tunnel_command("close", "deck@host", 18080, 8080)
        self.assertIn("127.0.0.1:18080:127.0.0.1:8080", opened)
        self.assertEqual(closed[-3:], ["-O", "exit", "deck@host"])

    def test_free_space_from_df(self):
        from deckprobe.commands import device

        out = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
               "tmpfs 100 40 60 40% /dev/shm\ntmpfs 100 55 45 55% /tmp\n")
        self.assertEqual(device.usage(out), {"/dev/shm": 40, "/tmp": 55})

    def test_a_diag_script_by_a_piece_of_its_name(self):
        from deckprobe.commands import explore

        scripts = {"probe_one.cjs": Path("probe_one.cjs"), "probe_two.py": Path("probe_two.py")}
        self.assertEqual(explore.pick_script(scripts, "two"), Path("probe_two.py"))
        with self.assertRaises(LookupError):
            explore.pick_script(scripts, "probe")


class FolderNameTest(unittest.TestCase):
    def test_runs_from_a_folder_with_another_name(self):
        copy = Path(tempfile.mkdtemp()) / "AnyName"
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests"))
        done = subprocess.run([sys.executable, "-I", str(copy / "deckprobe"), "run", "--list"],
                              capture_output=True, text=True, env=dict(os.environ, DECKPROBE_ENV_FILE=os.devnull))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("probe/smoke", done.stdout)


class CompareTest(unittest.TestCase):
    def test_added_removed_and_changed_leaves(self):
        result = compare({"a": 1, "b": {"c": 2}, "d": [1]}, {"a": 1, "b": {"c": 3}, "e": True})
        self.assertEqual(result["removed"], {"d.0": 1})
        self.assertEqual(result["added"], {"e": True})
        self.assertEqual(result["changed"], {"b.c": {"before": 2, "after": 3}})
        self.assertEqual(result["same"], 1)


if __name__ == "__main__":
    unittest.main()
