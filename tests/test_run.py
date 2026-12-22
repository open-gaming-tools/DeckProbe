import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lib import run
from lib.cdp import MessageTooLarge


class FakeSession:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.sent = reply or {}, error, []

    def call(self, method, params=None, timeout=8.0, max_bytes=None):
        self.sent.append((method, params, max_bytes))
        if self.error:
            raise self.error
        return {"result": self.reply}

    def close(self):
        pass


class WrapTest(unittest.TestCase):
    def test_the_snippet_sees_its_arguments(self):
        wrapped = run.wrap("({ n: args.n + 1 });\n", {"n": 1, "s": "x"})
        self.assertTrue(wrapped.startswith("((args) => (\n({ n: args.n + 1 })\n))("))
        self.assertTrue(wrapped.endswith('({"n": 1, "s": "x"})'))

    def test_arguments_read_as_json_or_text(self):
        self.assertEqual(run.parse_args(["n=3", "flag=true", "path=SteamClient.Apps", "list=[1,2]"]),
                         {"n": 3, "flag": True, "path": "SteamClient.Apps", "list": [1, 2]})

    def test_an_argument_without_a_value(self):
        with self.assertRaises(run.SnippetError):
            run.parse_args(["n"])

    def test_the_target_line(self):
        self.assertEqual(run.default_target("// target: qam\n(() => 1)()"), "qam")
        self.assertEqual(run.default_target("(() => 1)()"), "sjc")


class LookupTest(unittest.TestCase):
    def test_every_bundled_snippet_has_a_name(self):
        names = run.available()
        for name in ("probe/smoke", "probe/center-follow", "explore/members", "explore/scratch", "theme-vars"):
            self.assertIn(name, names)

    def test_a_project_folder_is_searched_too(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "mine.js").write_text("1")
        with mock.patch.dict("os.environ", {"DECKPROBE_SNIPPET_DIRS": str(folder)}):
            self.assertEqual(run.find("mine"), folder / "mine.js")

    def test_an_unknown_name(self):
        with self.assertRaises(run.SnippetError):
            run.find("nothing/here")


class EvaluateTest(unittest.TestCase):
    def test_a_value_comes_back_as_json(self):
        session = FakeSession({"result": {"type": "object", "value": {"a": 1}}})
        self.assertEqual(run.evaluate(session, "x", max_bytes=10), {"a": 1})
        method, params, limit = session.sent[0]
        self.assertEqual(
            (method, params["returnByValue"], params["awaitPromise"], limit), ("Runtime.evaluate", True, True, 10)
        )

    def test_a_json_string_is_decoded(self):
        session = FakeSession({"result": {"type": "string", "value": json.dumps({"pass": True})}})
        self.assertEqual(run.evaluate(session, "x"), {"pass": True})

    def test_a_thrown_error_is_reported(self):
        session = FakeSession(
            {"result": {"type": "object"}, "exceptionDetails": {"exception": {"description": "TypeError: x"}}}
        )
        with self.assertRaisesRegex(run.SnippetError, "TypeError"):
            run.evaluate(session, "x")

    def test_the_size_limit_reaches_the_reader(self):
        session = FakeSession(error=MessageTooLarge(2048, 1024))
        with self.assertRaises(MessageTooLarge):
            run.evaluate(session, "x", max_bytes=1024)


if __name__ == "__main__":
    unittest.main()
