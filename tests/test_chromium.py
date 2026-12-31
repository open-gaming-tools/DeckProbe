"""Runs the guarded probe through `cli.py` against a headless Chromium whose page is titled
SharedJSContext. Skipped when Chromium is not installed."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from datetime import datetime

from lib import run
from lib.audit import RunFolder
from lib.cdp import open_session
from lib.reads import GuardedSession
from lib.guard import SessionLock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHROMIUM = os.environ.get("DECKPROBE_CHROMIUM") or shutil.which("chromium") or "/opt/homebrew/bin/chromium"
PAGE = "data:text/html,<title>SharedJSContext</title>"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def lines(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(line) for line in f]


@unittest.skipUnless(os.path.exists(CHROMIUM), "Chromium is not installed")
class ChromiumTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="deckprobe-test-")
        cls.port = free_port()
        # why: Linux CI runners refuse Chromium's sandbox, and the page under test is local
        cls.browser = subprocess.Popen(
            [
                CHROMIUM,
                "--headless=new",
                "--no-sandbox",
                f"--remote-debugging-port={cls.port}",
                f"--user-data-dir={os.path.join(cls.tmp, 'profile')}",
                "--no-first-run",
                "--no-default-browser-check",
                PAGE,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + 30
        while True:
            try:
                if any(t.get("title") == "SharedJSContext" for t in cls.http("/json/list")):
                    break
            except OSError:
                pass
            if time.monotonic() > deadline:
                cls.tearDownClass()
                raise RuntimeError("Chromium did not come up")
            time.sleep(0.5)
        cls.env = dict(os.environ, DECK_CDP_HOST="127.0.0.1", DECK_CDP_PORT=str(cls.port), DECKPROBE_LOCK_DIR=cls.tmp)

    @classmethod
    def tearDownClass(cls):
        try:
            os.killpg(cls.browser.pid, signal.SIGTERM)
            cls.browser.wait(10)
        except subprocess.TimeoutExpired:
            os.killpg(cls.browser.pid, signal.SIGKILL)
            cls.browser.wait()
        except ProcessLookupError:
            pass
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def http(cls, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}{path}", timeout=5) as r:
            return json.load(r)

    def setUp(self):
        self.run_dir = tempfile.mkdtemp(dir=self.tmp)

    def write(self, name, reads_file):
        path = os.path.join(self.tmp, f"{name}.json")
        with open(path, "w") as f:
            json.dump(reads_file, f)
        return path

    def probe(self, reads_path, *args, background=False):
        cmd = [
            sys.executable,
            "-I",
            os.path.join(HERE, "cli.py"),
            "probe",
            reads_path,
            "--run-dir",
            self.run_dir,
            *args,
        ]
        if background:
            return subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=90)

    def audit(self):
        return lines(os.path.join(self.run_dir, "audit.jsonl"))

    def results(self):
        return lines(os.path.join(self.run_dir, "results.jsonl"))

    def test_n0_reads_after_the_list_settles(self):
        reads_file = self.write(
            "n0",
            {
                "level": "N0",
                "reads": [
                    {"name": "title", "expression": "document.title"},
                    {
                        "name": "busy",
                        "expression": "(() => { const t = performance.now(); "
                        "while (performance.now() - t < 80) {} return 1; })()",
                    },
                    {"name": "long", "expression": "/*" + "x" * 600 + "*/ 2"},
                    {"name": "version", "http": "/json/version"},
                ],
            },
        )
        started = time.monotonic()
        done = self.probe(reads_file)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertGreaterEqual(time.monotonic() - started, 10, "waits for ten quiet seconds")

        results = {r["read"]: r for r in self.results() if "read" in r}
        self.assertEqual(results["title"]["value"], "SharedJSContext")
        self.assertFalse(results["title"]["slow"])
        self.assertTrue(results["busy"]["slow"])
        self.assertGreaterEqual(results["busy"]["costMs"], 50)
        self.assertEqual(results["long"]["value"], 2)
        self.assertIn("Protocol-Version", results["version"]["value"])
        self.assertEqual(self.results()[-1]["end"], "ok")

        audit = self.audit()
        listings = [a for a in audit if a["method"] == "GET /json/list"]
        self.assertGreaterEqual(len(listings), 11)
        stamps = [datetime.fromisoformat(a["ts"].replace("Z", "+00:00")) for a in audit if a["kind"] == "http"]
        gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
        self.assertGreaterEqual(min(gaps), 0.99, "HTTP at most once a second")
        self.assertEqual(len(lines(os.path.join(self.run_dir, "targets.jsonl"))), len(listings))

        sent = [a for a in audit if a["kind"] == "cdp"]
        self.assertEqual([a["read"] for a in sent], ["title", "busy", "long"])
        for line in sent:
            self.assertTrue(line["ts"].endswith("Z"))
            self.assertEqual(line["target"]["type"], "page")
            self.assertEqual(line["method"], "Runtime.evaluate")
            self.assertEqual(
                (line["params"]["returnByValue"], line["params"]["silent"], line["params"]["timeout"]),
                (True, True, 1000),
            )
            self.assertEqual(line["outcome"], "ok")
            self.assertGreater(line["replyBytes"], 0)
            self.assertIn("durationMs", line)
        self.assertIn("…(+", sent[2]["params"]["expression"])
        self.assertEqual([a["method"] for a in audit if a["kind"] == "ws"], ["open", "close"])

    def test_n1_reads_release_its_object_group(self):
        reads_file = self.write("n1", {"level": "N1", "reads": [
            {"name": "enable", "method": "Runtime.enable"},
            {"name": "later", "expression": "new Promise(r => setTimeout(() => r(7), 20))", "awaitPromise": True},
            {"name": "obj", "expression": "({ twice(x) { return x * 2; } })", "keep": True},
            {"name": "twice", "on": "obj", "function": "function (x) { return this.twice(x); }", "arguments": [21]},
            {"name": "disable", "method": "Runtime.disable"},
        ]})
        done = self.probe(reads_file, "--level", "N1", "--boot-read")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        results = {r["read"]: r for r in self.results() if "read" in r}
        self.assertEqual((results["later"]["value"], results["twice"]["value"]), (7, 42))
        contexts = [e for e in results["enable"]["events"] if e["method"] == "Runtime.executionContextCreated"]
        self.assertTrue(contexts and "uniqueId" in contexts[0]["params"]["context"])
        methods = [a["method"] for a in self.audit() if a["kind"] != "http"]
        self.assertEqual(methods[-2:], ["Runtime.releaseObjectGroup", "close"])

    def test_n1_chain_reaches_a_closure_and_keeps_no_function_text(self):
        # The marker is joined inside the page, so only the function's own text holds it whole.
        closure = ("(() => { const table = { 1: { exports: {} }, 2: { exports: {} } }; "
                   "const arrive = eval(\"(parent, record) => { /* chain\" + \"Marker */ return table[record]; }\"); "
                   "return arrive.bind(null, 0); })()")
        reads_file = self.write(
            "chain",
            {
                "level": "N1",
                "reads": [
                    {"name": "push", "expression": closure, "keep": True},
                    {"name": "fn", "properties": "push", "keep": {"own": "value"}},
                    {"name": "target", "properties": "fn", "keep": {"internal": "[[TargetFunction]]"}, "names": True},
                    {"name": "scopes", "properties": "target", "keep": {"internal": "[[Scopes]]"}, "names": True},
                    {"name": "list", "properties": "scopes", "names": True},
                    {"name": "closure", "properties": "scopes", "keep": {"scope": 0}},
                    {"name": "vars", "properties": "closure"},
                    {
                        "name": "tables",
                        "on": "push",
                        "refs": ["scopes"],
                        "function": (
                            "function (scopes) { let tables = 0; "
                            "for (let i = 0; i < scopes.length; i++) { const s = scopes[i]; "
                            "if (s.object === globalThis) continue; "
                            "for (const k of Object.getOwnPropertyNames(s.object)) { "
                            "const d = Object.getOwnPropertyDescriptor(s.object, k); "
                            "const v = d && d.value; if (v && typeof v === 'object' && Object.keys(v).length && "
                            "Object.keys(v).every((x) => v[x] && 'exports' in v[x])) tables++; } } "
                            "return { scopes: scopes.length, "
                            "last: scopes[scopes.length - 1].object === globalThis, tables }; }"
                        ),
                    },
                ],
            },
        )
        done = self.probe(reads_file, "--level", "N1", "--boot-read")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        values = {r["read"]: r["value"] for r in self.results() if "read" in r}
        self.assertRegex(values["target"]["internal"]["names"]["[[TargetFunction]]"], r"^function:\d+$")
        self.assertEqual((values["target"]["kept"], values["scopes"]["kept"]), ("function", "internal#scopeList"))
        self.assertEqual(values["list"]["own"]["names"]["0"], "scope:Closure")
        self.assertEqual(values["closure"]["kept"], "scope:Closure")
        self.assertIn("object", values["vars"]["own"]["kinds"])
        self.assertEqual((values["tables"]["last"], values["tables"]["tables"]), (True, 1))
        for name in ("results.jsonl", "audit.jsonl"):
            with open(os.path.join(self.run_dir, name)) as f:
                self.assertNotIn("chainMarker", f.read())
        self.assertNotIn("chainMarker", done.stdout)
        methods = [a["method"] for a in self.audit() if a["kind"] == "cdp"]
        self.assertEqual(methods.count("Runtime.getProperties"), 6)
        self.assertEqual(methods[-1], "Runtime.releaseObjectGroup")

    def test_forbidden_methods_are_refused_unsent(self):
        for method, params in (
            ("Page.navigate", {"url": "about:blank"}),
            ("Page.reload", {}),
            ("Target.closeTarget", {"targetId": "x"}),
            ("Input.dispatchKeyEvent", {"type": "keyDown"}),
            ("Debugger.pause", {}),
            ("Browser.close", {}),
        ):
            with self.subTest(method=method):
                reads_file = self.write("bad", {"level": "N3", "reads": [
                    {"name": "title", "expression": "document.title"},
                    {"name": "bad", "method": method, "params": params}]})
                done = self.probe(reads_file, "--level", "N3", "--boot-read")
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn("never allowed", done.stdout)
                self.assertEqual(self.audit(), [], "nothing at all was sent")
        page = [t for t in self.http("/json/list") if t.get("title") == "SharedJSContext"]
        self.assertEqual(len(page), 1)
        self.assertEqual(page[0]["url"], PAGE)

    def test_a_second_session_is_refused(self):
        reads_file = self.write("slow", {"level": "N0", "reads": [
            {"name": "title", "expression": "document.title"},
            {"name": "later", "expression": "document.title", "delayMs": 4000}]})
        first = self.probe(reads_file, "--boot-read", background=True)
        try:
            deadline = time.monotonic() + 15
            while not any(a["method"] == "open" for a in self.audit()):
                self.assertLess(time.monotonic(), deadline, "the first session never opened")
                time.sleep(0.1)
            other_dir, self.run_dir = self.run_dir, tempfile.mkdtemp(dir=self.tmp)
            second = self.probe(reads_file, "--boot-read")
            self.assertEqual(second.returncode, 2, second.stdout)
            self.assertIn("another probe session", second.stdout)
            self.assertEqual(self.audit(), [])
            self.run_dir = other_dir
        finally:
            out, _ = first.communicate(timeout=30)
        self.assertEqual(first.returncode, 0, out)

    def test_the_lock_also_holds_against_a_session_opened_in_process(self):
        folder = RunFolder(tempfile.mkdtemp(dir=self.tmp))
        target = next(t for t in self.http("/json/list") if t.get("title") == "SharedJSContext")
        with SessionLock(self.port, self.tmp):
            session = GuardedSession("127.0.0.1", self.port, target, "N0", folder, "held")
            session.open()
            try:
                done = self.probe(self.write("one", {"reads": [{"name": "t", "expression": "1"}]}), "--boot-read")
                self.assertEqual(done.returncode, 2)
                self.assertIn("another probe session", done.stdout)
            finally:
                session.close()

    def test_a_timeout_ends_the_run(self):
        reads_file = self.write("spin", {"level": "N0", "reads": [
            {"name": "spin", "expression": "(() => { while (true) {} })()"},
            {"name": "after", "expression": "document.title"}]})
        done = self.probe(reads_file, "--boot-read")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        sent = [a for a in self.audit() if a["kind"] == "cdp"]
        self.assertEqual(len(sent), 1, "the read after the timeout is never sent")
        self.assertEqual((sent[0]["read"], sent[0]["outcome"]), ("spin", "timeout"))
        self.assertLess(sent[0]["durationMs"], 5000)
        self.assertEqual(self.audit()[-1]["method"], "close")
        self.assertEqual(self.results()[-1]["end"], "timeout")
        self.assertIn("Browser", self.http("/json/version"))

    def test_an_oversized_result_ends_the_run(self):
        reads_file = self.write("big", {"reads": [
            {"name": "big", "expression": "'x'.repeat(70000)"},
            {"name": "after", "expression": "document.title"}]})
        done = self.probe(reads_file, "--boot-read")
        self.assertEqual(done.returncode, 1)
        sent = [a for a in self.audit() if a["kind"] == "cdp"]
        self.assertEqual([(a["read"], a["outcome"]) for a in sent], [("big", "too-large")])


    def snippet(self, name, args, page_script="", keep=False):
        """Runs a bundled snippet after `page_script`; the page is cleared after unless `keep`."""
        session = open_session("127.0.0.1", self.port, "SharedJSContext")
        try:
            if page_script:
                run.evaluate(session, page_script)
            return run.evaluate(session, run.wrap(run.find(name).read_text(encoding="utf-8"), args))
        finally:
            if not keep:
                self.clear(session)
            session.close()

    def snippet_value(self, expression):
        """Reads a value after the clicks a snippet put off have run, and clears the page."""
        session = open_session("127.0.0.1", self.port, "SharedJSContext")
        try:
            return run.evaluate(session, f"new Promise((r) => setTimeout(() => r({expression}), 50))")
        finally:
            self.clear(session)
            session.close()

    @staticmethod
    def clear(session):
        run.evaluate(session, "document.body.replaceChildren(), delete globalThis.SteamUIStore,"
                              " delete globalThis.clicked, delete globalThis.HostGlobal")

    def test_every_bundled_snippet_compiles(self):
        session = open_session("127.0.0.1", self.port, "SharedJSContext")
        session.call("Runtime.enable")
        try:
            for name in run.available():
                with self.subTest(name=name):
                    source = run.wrap(run.find(name).read_text(encoding="utf-8"), {})
                    reply = session.call("Runtime.compileScript",
                                         {"expression": source, "sourceURL": name, "persistScript": False})
                    self.assertNotIn("exceptionDetails", reply.get("result", {}))
        finally:
            session.call("Runtime.disable")
            session.close()

    def test_react_finds_the_record_that_points_back_to_the_element(self):
        page = """(() => {
          const el = document.body.appendChild(document.createElement("div"));
          el.className = "row";
          function Panel() {}
          el.someKey = { type: "div", key: null, memoizedProps: { a: 1 } };
          el.otherKey = { stateNode: el, type: "div", key: "k", memoizedProps: { b: 1, a: 2 },
                          return: { type: Panel, key: null, memoizedProps: null, return: null } };
        })()"""
        found = self.snippet("explore/react", {"selector": ".row"}, page)
        self.assertEqual([(c["name"], c["kind"], c["props"]) for c in found["chain"]],
                         [("div", "element", ["a", "b"]), ("Panel", "component", [])])

    def test_smoke_checks_the_order_only_when_asked(self):
        page = """(() => {
          globalThis.SteamUIStore = { WindowStore: { GamepadUIMainWindowInstance: { BrowserWindow: window } } };
          document.body.innerHTML = '<div class="v"><div class="b"></div>'
            + '<div id="m"><div class="r"><div class="c"></div></div></div></div>';
        })()"""
        args = {"mount": "m", "viewport": ".v", "row": ".r", "card": ".c", "focus": "f", "before": ""}
        self.assertEqual(self.snippet("probe/smoke", args, page)["failures"], [])
        self.assertEqual(self.snippet("probe/smoke", {**args, "before": ".b"}, page)["failures"], ["mount-not-before"])

    def test_click_text_takes_the_innermost_match_and_leaves_an_open_section(self):
        page = """(() => {
          document.body.innerHTML = '<div role=button id=a><span>Save</span></div>'
            + '<div id=box><button aria-expanded=true>Save</button></div>';
          globalThis.clicked = [];
          for (const b of document.querySelectorAll('[role=button], button'))
            b.addEventListener('click', () => clicked.push(b.id || 'open'));
        })()"""
        self.assertTrue(self.snippet("actions/click-text", {"texts": ["Save"]}, page, keep=True))
        self.assertTrue(self.snippet("actions/click-text", {"texts": ["Save"], "within": "#box"}, keep=True))
        self.assertFalse(self.snippet("actions/click-text", {"texts": ["Gone"]}, keep=True))
        self.assertEqual(self.snippet_value("clicked"), ["a"])

    def test_pick_matches_a_label_in_any_case_inside_the_last_dialog(self):
        page = """(() => {
          document.body.innerHTML = '<div class=d><button>Apply</button></div><div class=d><b role=tab>APPLY</b></div>';
        })()"""
        last_dialog = {"labels": ["apply"], "within": ".d"}
        self.assertTrue(self.snippet("actions/pick", last_dialog, page))
        self.assertFalse(self.snippet("actions/pick", {**last_dialog, "selector": "button"}, page))

    def test_strip_tab_by_place_or_by_what_it_holds(self):
        page = """(() => {
          document.body.innerHTML = '<i role=tab id=t0></i><i role=tab id=t1><svg class=mine></svg></i>'
            + '<i role=tab id=t2></i>';
          globalThis.clicked = [];
          for (const t of document.querySelectorAll('[role=tab]'))
            t.addEventListener('click', () => clicked.push(t.id));
        })()"""
        self.assertEqual(self.snippet("actions/strip-tab", {"index": -1}, page, keep=True), 3)
        self.assertEqual(self.snippet("actions/strip-tab", {"holding": ".mine"}, keep=True), 3)
        self.assertEqual(self.snippet("actions/strip-tab", {"holding": ".none"}, keep=True), 0)
        self.assertEqual(self.snippet_value("clicked"), ["t2", "t1"])

    def test_shown_needs_a_box(self):
        page = "document.body.innerHTML = '<p class=x>a</p><p class=x hidden>b</p>'"
        self.assertFalse(self.snippet("actions/shown", {"selector": ".x"}, page))
        self.assertTrue(self.snippet("actions/shown", {"selector": "p:first-child"}, page))

    def test_the_quick_access_box_is_the_tab_on_screen(self):
        page = """document.body.innerHTML = '<div style="position: absolute; left: 40px; width: 300px">'
          + '<div id="quickaccess_content_1" hidden>a</div>'
          + '<div id="quickaccess_content_2" style="height: 200px">b</div></div>'"""
        box = self.snippet("capture/qam-box", {"scope": "#none"}, page)
        self.assertEqual((box["x"], box["width"], box["height"]), (40, 300, 200))

    def test_the_host_mark(self):
        page = "globalThis.HostGlobal = 1"
        found = self.snippet("device/host-mark", {"global": "HostGlobal", "resource": "http://127.0.0.1:1/"}, page)
        self.assertEqual((found["global"], found["latestFetch"]), (True, -1))
        self.assertGreater(found["origin"], 0)
        self.assertFalse(self.snippet("device/host-mark", {"global": "", "resource": ""})["global"])


if __name__ == "__main__":
    unittest.main()
