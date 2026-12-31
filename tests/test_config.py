import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lib import config


class EnvFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.env = self.folder / ".env"
        self.env.write_text(
            'DECK_CDP_PORT=18080\nDECKPROBE_ROW_SEL=".row"\nOTHER_TOKEN=x\nDECK_SUDO_PASS="not-a-password"\n# note\n'
        )
        config._hidden.clear()

    def load(self, environ):
        with mock.patch.dict(os.environ, environ, clear=True):
            config.load_env_file(self.env)
            return dict(os.environ)

    def test_only_the_tools_keys_are_loaded(self):
        loaded = self.load({})
        self.assertEqual(loaded.get("DECK_CDP_PORT"), "18080")
        self.assertEqual(loaded.get("DECKPROBE_ROW_SEL"), ".row")
        self.assertNotIn("OTHER_TOKEN", loaded)

    def test_the_environment_wins(self):
        self.assertEqual(self.load({"DECK_CDP_PORT": "9222"})["DECK_CDP_PORT"], "9222")

    def test_the_sudo_password_stays_out_of_the_environment(self):
        self.assertNotIn("DECK_SUDO_PASS", self.load({}))
        self.assertEqual(config.sudo_password(), "not-a-password")

    def test_found_going_up(self):
        nested = self.folder / "a" / "b"
        nested.mkdir(parents=True)
        self.assertEqual(config.find_upwards(".env", nested), self.env)


class BootstrapTest(unittest.TestCase):
    def test_an_exported_sudo_password_never_reaches_a_child(self):
        code = ("import os, subprocess, sys; from lib import config; config.bootstrap(); "
                "print(subprocess.run([sys.executable, '-c', 'import os; print(\"DECK_SUDO_PASS\" in os.environ)'], "
                "capture_output=True, text=True).stdout.strip(), config.sudo_password())")
        env = dict(os.environ, DECK_SUDO_PASS="not-a-password", DECKPROBE_ENV_FILE=os.devnull)
        root = Path(__file__).resolve().parent.parent
        done = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout.split(), ["False", "not-a-password"])


class ConfigFileTest(unittest.TestCase):
    def test_selectors_and_paths_from_the_config_file(self):
        folder = Path(tempfile.mkdtemp())
        path = folder / config.CONFIG_NAME
        path.write_text(json.dumps({"selectors": {"ROW_SEL": ".r"}, "screenshots_dir": "shots"}))
        with mock.patch.dict(os.environ, {"DECKPROBE_ROW_SEL": ".kept"}, clear=True):
            config.load_config_file(config.ConfigFile(path, True))
            self.assertEqual(os.environ["DECKPROBE_ROW_SEL"], ".kept")
            self.assertEqual(os.environ["DECKPROBE_SCREENSHOTS_DIR"], str(folder / "shots"))


class WhichConfigTest(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp()).resolve()
        self.project, self.checkout = base / "project", base / "tools" / "checkout"
        self.inside = self.project / "src"
        self.inside.mkdir(parents=True)
        self.checkout.mkdir(parents=True)

    def write(self, folder, **values):
        (folder / config.CONFIG_NAME).write_text(json.dumps(values))
        return folder / config.CONFIG_NAME

    def find(self, start):
        upwards = config.find_upwards
        with mock.patch.object(config, "find_upwards", lambda name, start=self.checkout: upwards(name, start)):
            return config.config_file(start)

    def load(self, file):
        with mock.patch.dict(os.environ, {}, clear=True):
            return config.load_config_file(file), dict(os.environ)

    def test_the_current_folder_comes_before_the_checkout(self):
        beside = self.write(self.checkout)
        self.assertEqual(self.find(self.inside), (beside, True))
        project = self.write(self.project)
        self.assertEqual(self.find(self.inside), (project, False))

    def test_a_checkout_inside_the_project_keeps_the_projects_file_trusted(self):
        path = self.write(self.project)
        self.checkout = self.project / "deckprobe"
        self.checkout.mkdir()
        self.assertEqual(self.find(self.inside), (path, True))

    def test_none_found(self):
        self.assertIsNone(self.find(self.inside))

    @unittest.skipUnless(hasattr(os, "getuid"), "files have no owner here")
    def test_another_users_file_is_not_read(self):
        self.write(self.project)
        with mock.patch("os.getuid", return_value=os.getuid() + 1):
            self.assertIsNone(self.find(self.inside))

    def test_only_a_trusted_file_says_what_root_changes(self):
        path = self.write(self.project, plugins_dir="/etc", plugin_service="x.service", snippet_dirs="s")
        left_out, environ = self.load(config.ConfigFile(path, False))
        self.assertEqual(left_out, ["plugins_dir", "plugin_service"])
        self.assertEqual(environ, {"DECKPROBE_SNIPPET_DIRS": str(self.project / "s")})
        self.assertEqual(self.load(config.ConfigFile(path, True))[1]["DECKPROBE_PLUGINS_DIR"], "/etc")

    def test_a_selector_cannot_set_an_option(self):
        path = self.write(self.project, selectors={"ALLOW_LAN": "1", "TUNNEL_DIR": "/x", "MY_SEL": ".m"})
        left_out, environ = self.load(config.ConfigFile(path, True))
        self.assertEqual(left_out, ["selectors.ALLOW_LAN", "selectors.TUNNEL_DIR"])
        self.assertEqual(environ, {"DECKPROBE_MY_SEL": ".m"})

    def test_a_broken_file_is_named(self):
        path = self.project / config.CONFIG_NAME
        for text in ("{", "[]"):
            path.write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(SystemExit, config.CONFIG_NAME):
                self.load(config.ConfigFile(path, True))

    def test_the_command_says_which_file_and_never_reads_an_env_there(self):
        path = self.write(self.project, selectors={"ROW_SEL": ".r"}, plugin_service="x")
        (self.project / ".env").write_text("DECKPROBE_CARD_SEL=.c\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(config.PREFIXES)}
        done = subprocess.run([sys.executable, "-B", str(config.ROOT / "deckprobe"), "config"], cwd=self.inside,
                              env={**env, "DECKPROBE_ENV_FILE": ""}, capture_output=True, text=True)
        shown = json.loads(done.stdout)
        self.assertEqual((shown["file"], shown["ignored"]), (str(path), ["plugin_service"]))
        self.assertEqual(shown["settings"]["DECKPROBE_ROW_SEL"], ".r")
        self.assertNotIn("DECKPROBE_CARD_SEL", shown["settings"])
        self.assertIn("ignored plugin_service", done.stderr)


class DefaultsTest(unittest.TestCase):
    def test_loopback_and_the_clients_port(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.endpoint(), ("127.0.0.1", 8080))

    def test_a_port_that_is_not_a_number(self):
        with mock.patch.dict(os.environ, {"DECK_CDP_PORT": "80a"}, clear=True), self.assertRaises(SystemExit):
            config.endpoint()

    def test_captures_go_to_the_users_cache(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/c"}, clear=True):
            self.assertEqual(config.output_dir("screenshots"), Path("/c/deckprobe/screenshots"))
        with mock.patch.dict(os.environ, {"DECKPROBE_VIDEOS_DIR": "/v"}, clear=True):
            self.assertEqual(config.output_dir("videos"), Path("/v"))


if __name__ == "__main__":
    unittest.main()
