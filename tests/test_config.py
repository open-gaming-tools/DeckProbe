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
            config.load_config_file(path)
            self.assertEqual(os.environ["DECKPROBE_ROW_SEL"], ".kept")
            self.assertEqual(os.environ["DECKPROBE_SCREENSHOTS_DIR"], str(folder / "shots"))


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
