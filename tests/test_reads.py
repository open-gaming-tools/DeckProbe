import json
import os
import tempfile
import unittest
from unittest import mock

from lib import reads as reads_mod
from lib.audit import RunFolder, truncate
from lib.reads import Ended, GuardedSession, plan, run_reads
from lib.cdp import OP_PING
from lib.guard import Refused, SessionLock
from tests.support import Peer, frame, text

TARGET = {"id": "T1", "type": "page", "title": "SharedJSContext", "webSocketDebuggerUrl": "ws://127.0.0.1:1/devtools/page/T1"}

# From a bound function to one of the scopes its target closes over.
CHAIN = [{"name": "list", "expression": "self.chunks.push", "keep": True},
        {"name": "fn", "properties": "list", "keep": {"own": "value"}},
        {"name": "target", "properties": "fn", "keep": {"internal": "[[TargetFunction]]"}, "names": True},
        {"name": "scopes", "properties": "target", "keep": {"internal": "[[Scopes]]"}},
        {"name": "first", "properties": "scopes", "keep": {"scope": 0}, "names": True}]

SOURCE = "function arrive(parentPush, record) { /* the client's own code */ return record; }"


def remote(type_, object_id=None, **extra):
    value = {"type": type_, **extra}
    if type_ == "function":
        value.update(className="Function", description=SOURCE)
    if object_id:
        value["objectId"] = object_id
    return value


def listings():
    """Object id to (own properties, internal properties) along CHAIN."""
    return {
        "o.wrapper": (
            [
                {"name": "value", "value": remote("function", "o.push")},
                {"name": "costMs", "value": remote("number", value=0.1)},
            ],
            [],
        ),
        "o.push": (
            [{"name": "name", "value": remote("string", value="bound arrive")}],
            [
                {"name": "[[Prototype]]", "value": remote("function", "o.proto")},
                {"name": "[[TargetFunction]]", "value": remote("function", "o.target")},
                {"name": "[[BoundThis]]", "value": remote("object", subtype="null", value=None)},
            ],
        ),
        "o.target": (
            [{"name": "length", "value": remote("number", value=2)}],
            [
                {
                    "name": "[[Scopes]]",
                    "value": remote("object", "o.scopes", subtype="internal#scopeList", description="Scopes[2]"),
                }
            ],
        ),
        "o.scopes": (
            [
                {
                    "name": "0",
                    "value": remote("object", "o.closure", subtype="internal#scope", description="Closure (arrive)"),
                },
                {"name": "1", "value": remote("object", "o.global", subtype="internal#scope", description="Global")},
            ],
            [],
        ),
        "o.closure": (
            [
                {"name": "load", "value": remote("function", "o.load")},
                {"name": "account", "value": remote("string", value="a name")},
                {"name": "pending", "get": remote("function", "o.getter"), "set": remote("undefined")},
            ],
            [],
        ),
    }


def listing_reply(msg):
    """Replies as Chromium does along CHAIN, every function carrying its source text."""
    own, internal = listings().get(msg["params"].get("objectId"), ([], []))
    return text({"id": msg["id"], "result": {"result": own, "internalProperties": internal}})


def value_obj(msg, value, cost=0.2):
    return {"id": msg["id"], "result": {"result": {"type": "object", "value": {"value": value, "costMs": cost}}}}


def value_reply(msg, value, cost=0.2):
    return text(value_obj(msg, value, cost))


class PlanTest(unittest.TestCase):
    def test_reads_become_measured_evaluations(self):
        reads = plan({"reads": [{"name": "path", "expression": "location.pathname"}]}, "N0")
        params = reads[0].params
        self.assertEqual(reads[0].method, "Runtime.evaluate")
        self.assertIn("\nlocation.pathname\n", params["expression"])
        self.assertIn("performance.now()", params["expression"])
        self.assertEqual((params["returnByValue"], params["silent"], params["timeout"]), (True, True, 1000))

    def test_timeouts(self):
        self.assertEqual(
            plan({"timeoutMs": 5000, "reads": [{"name": "a", "expression": "1"}]}, "N0")[0].params["timeout"], 5000
        )
        with self.assertRaisesRegex(Refused, "timeout"):
            plan({"reads": [{"name": "a", "expression": "1", "timeoutMs": 6000}]}, "N0")

    def test_delay_takes_its_earlier_name_too(self):
        reads = plan({"reads": [{"name": "a", "expression": "1", "delayMs": 20},
                                {"name": "b", "expression": "1", "pauseMs": 30}]}, "N0")
        self.assertEqual([r.delay_ms for r in reads], [20, 30])

    def test_one_forbidden_read_refuses_the_whole_file(self):
        reads_file = {"level": "N3", "reads": [{"name": "ok", "expression": "1"},
                                          {"name": "nav", "method": "Page.navigate", "params": {"url": "about:blank"}}]}
        with self.assertRaisesRegex(Refused, "'nav': Page.navigate is never allowed"):
            plan(reads_file, "N3")

    def test_levels_are_opted_into(self):
        with self.assertRaisesRegex(Refused, "written for N1"):
            plan({"level": "N1", "reads": [{"name": "a", "expression": "1"}]}, "N0")
        with self.assertRaisesRegex(Refused, "declared"):
            plan({"reads": [{"name": "a", "expression": "1"}]}, "N2")
        reads = plan(
            {
                "level": "N2",
                "reads": [{"name": "b", "method": "Runtime.addBinding", "params": {"name": "__deckprobe_b"}}],
            },
            "N2",
        )
        self.assertEqual(reads[0].method, "Runtime.addBinding")

    def test_n1_shapes_are_refused_at_n0(self):
        for read in ({"name": "k", "expression": "document", "keep": True},
                     {"name": "p", "expression": "Promise.resolve(1)", "awaitPromise": True},
                     {"name": "e", "method": "Runtime.enable"}):
            with self.subTest(read=read), self.assertRaises(Refused):
                plan({"reads": [read]}, "N0")

    def test_calls_need_a_kept_object(self):
        kept = {"name": "doc", "expression": "document", "keep": True}
        call = {"name": "title", "on": "doc", "function": "function () { return this.title; }"}
        reads = plan({"level": "N1", "reads": [kept, call]}, "N1")
        self.assertEqual(reads[1].params["returnByValue"], True)
        self.assertEqual(reads[0].params["objectGroup"], "deckprobe")
        with self.assertRaisesRegex(Refused, "earlier read with keep"):
            plan({"level": "N1", "reads": [call, kept]}, "N1")
        release = {"name": "free", "method": "Runtime.releaseObjectGroup", "params": {"objectGroup": "deckprobe"}}
        with self.assertRaisesRegex(Refused, "earlier read with keep"):
            plan({"level": "N1", "reads": [kept, release, call]}, "N1")

    def test_evaluations_go_through_the_measured_forms(self):
        with self.assertRaisesRegex(Refused, "cost is measured"):
            plan({"reads": [{"name": "raw", "method": "Runtime.evaluate", "params": {"expression": "1"}}]}, "N0")
        listing = {
            "objectId": "1.2.3",
            "ownProperties": True,
            "accessorPropertiesOnly": False,
            "generatePreview": False,
        }
        with self.assertRaisesRegex(Refused, "properties read"):
            plan(
                {"level": "N1", "reads": [{"name": "raw", "method": "Runtime.getProperties", "params": listing}]}, "N1"
            )

    def test_a_chain_from_a_function_to_one_scope(self):
        reads = plan(
            {
                "level": "N1",
                "reads": CHAIN
                + [
                    {
                        "name": "shape",
                        "on": "list",
                        "refs": ["scopes", "first"],
                        "arguments": [3],
                        "function": "function (s, f, n) {}",
                    },
                    {"name": "bare", "on": "scopes", "function": "function () { return this.length; }"},
                    {"name": "mixed", "on": "first", "refs": ["list"], "function": "function (l) {}"},
                ],
            },
            "N1",
        )
        listings = [r for r in reads if r.kind == "properties"]
        self.assertEqual([r.keep for r in listings], [("own", "value"), ("internal", "[[TargetFunction]]"),
                                                       ("internal", "[[Scopes]]"), ("scope", "0")])
        for r in listings:
            self.assertEqual(r.method, "Runtime.getProperties")
            self.assertEqual(r.params, {"objectId": f"<{r.on}>", "ownProperties": True,
                                        "accessorPropertiesOnly": False, "generatePreview": False})
        shape, bare, mixed = reads[-3:]
        self.assertEqual(shape.params["arguments"], [{"objectId": "<scopes>"}, {"objectId": "<first>"}, {"value": 3}])
        self.assertIn(").apply(this.value, args);", shape.params["functionDeclaration"])
        self.assertIn(").apply(this, args);", bare.params["functionDeclaration"])
        self.assertNotIn("keptCostMs", bare.params["functionDeclaration"])
        self.assertIn(
            ".apply(this, args.map((a, i) => [0].includes(i) ? a.value : a));", mixed.params["functionDeclaration"]
        )

    def test_a_kept_read_keeps_its_measured_form(self):
        reads = plan({"level": "N1", "reads": [{"name": "doc", "expression": "document", "keep": True},
                                               {"name": "t", "on": "doc", "function": "function () {}"}]}, "N1")
        self.assertTrue(reads[1].params["functionDeclaration"].endswith(
            ").apply(this.value, args); return { value: __deckprobe_value, "
            "costMs: performance.now() - __deckprobe_t0, keptCostMs: this.costMs }; }"))

    def test_property_listings_that_are_refused(self):
        kept = {"name": "list", "expression": "x", "keep": True}
        for read, reason in (
                ({"name": "p", "properties": "nothing"}, "earlier read with keep"),
                ({"name": "p", "properties": "list", "keep": {"own": "value", "internal": "x"}}, "keep one value"),
                ({"name": "p", "properties": "list", "keep": {"other": "x"}}, "keep one value"),
                ({"name": "p", "properties": "list", "keep": "value"}, "keep one value"),
                ({"name": "p", "properties": "list", "keep": {"own": ""}}, "needs a property name"),
                ({"name": "p", "properties": "list", "keep": {"internal": 3}}, "needs a property name"),
                ({"name": "p", "properties": "list", "keep": {"scope": -1}}, "by its position"),
                ({"name": "p", "properties": "list", "keep": {"scope": "0"}}, "by its position"),
                ({"name": "p", "properties": "list", "keep": {"scope": True}}, "by its position"),
                ({"name": "p", "properties": "list", "names": "yes"}, "true or false"),
                ({"name": "p", "properties": "list", "params": {}}, "unknown keys"),
                ({"name": "f", "on": "list", "refs": ["nothing"], "function": "function () {}"}, "'refs'"),
                ({"name": "f", "on": "list", "refs": "list", "function": "function () {}"}, "'refs'")):
            with self.subTest(read=read), self.assertRaisesRegex(Refused, reason):
                plan({"level": "N1", "reads": [kept, read]}, "N1")
        with self.assertRaises(Refused):
            plan({"reads": [kept, {"name": "p", "properties": "list"}]}, "N0")
        release = {"name": "free", "method": "Runtime.releaseObjectGroup", "params": {"objectGroup": "deckprobe"}}
        with self.assertRaisesRegex(Refused, "earlier read with keep"):
            plan({"level": "N1", "reads": CHAIN[:2] + [release, {"name": "p", "properties": "fn"}]}, "N1")

    def test_malformed_files(self):
        for reads_file in (
            {"reads": []},
            {"reads": [{"expression": "1"}]},
            {"extra": 1, "reads": [{"name": "a", "expression": "1"}]},
            {"reads": [{"name": "a", "expression": "1"}, {"name": "a", "expression": "2"}]},
            {"reads": [{"name": "a", "expression": "1", "http": "/json/list"}]},
            {"reads": [{"name": "a", "expression": "1", "keeep": True}]},
            {"reads": [{"name": "a", "http": "/json/new"}]},
            {"reads": [{"name": "a", "expression": "1", "delayMs": -1}]},
            {"reads": [{"name": "a", "expression": "1", "pauseMs": 60_001}]},
            [],
        ):
            with self.subTest(reads_file=reads_file), self.assertRaises(Refused):
                plan(reads_file, "N0")


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = RunFolder(self.dir.name)

    def session(self, script, level="N0"):
        peer = Peer(script)
        self.addCleanup(peer.stop)
        session = GuardedSession("127.0.0.1", 1, TARGET, level, self.folder, "t")
        session.sock, session.opened = peer.client, True
        return session, peer

    def audit(self):
        path = os.path.join(self.dir.name, "audit.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]

    def evaluate(self, session, expression="1"):
        return session.send(
            "Runtime.evaluate",
            plan({"reads": [{"name": "r", "expression": expression}]}, session.level)[0].params,
            read="r",
        )

    def test_audits_each_message(self):
        session, _ = self.session(lambda m: value_reply(m, "SharedJSContext"))
        reply, _ = self.evaluate(session, "document.title")
        self.assertEqual(reply["result"]["result"]["value"]["value"], "SharedJSContext")
        line = self.audit()[-1]
        self.assertTrue(line["ts"].endswith("Z"))
        self.assertEqual(line["target"], {"id": "T1", "type": "page"})
        self.assertEqual(
            (line["kind"], line["method"], line["read"], line["outcome"]), ("cdp", "Runtime.evaluate", "r", "ok")
        )
        self.assertIn("document.title", line["params"]["expression"])
        self.assertGreater(line["replyBytes"], 0)
        self.assertIn("durationMs", line)
        self.assertEqual((line["costMs"], line["slow"]), (0.2, False))

    def test_flags_a_slow_read(self):
        session, _ = self.session(lambda m: value_reply(m, 1, cost=80.0))
        self.evaluate(session)
        self.assertTrue(self.audit()[-1]["slow"])

    def test_an_oversized_reply_ends_the_run(self):
        session, peer = self.session(lambda m: value_reply(m, "x" * (64 * 1024)))
        with self.assertRaises(Ended) as caught:
            self.evaluate(session)
        self.assertEqual(caught.exception.outcome, "too-large")
        self.assertIsNone(session.sock)
        self.assertEqual(self.audit()[-2]["outcome"], "too-large")
        self.assertEqual(self.audit()[-1]["method"], "close")
        with self.assertRaises(Ended):
            self.evaluate(session)
        self.assertEqual(len(peer.received), 1, "nothing is sent after the run ended")

    def test_a_reply_at_the_limit_passes(self):
        def script(m):
            return value_reply(m, "x" * (64 * 1024 - len(json.dumps(value_obj(m, "")))))

        session, _ = self.session(script)
        self.evaluate(session)
        self.assertEqual(self.audit()[-1]["replyBytes"], 64 * 1024)

    def test_the_cdp_timeout_ends_the_run(self):
        session, _ = self.session(
            lambda m: text({"id": m["id"], "error": {"code": -32000, "message": "Execution was terminated"}})
        )
        with self.assertRaises(Ended) as caught:
            self.evaluate(session, "while (true) {}")
        self.assertEqual(caught.exception.outcome, "timeout")
        self.assertEqual(session.ended, "timeout")

    def test_an_exception_ends_the_run(self):
        session, _ = self.session(
            lambda m: text(
                {
                    "id": m["id"],
                    "result": {
                        "result": {"type": "object"},
                        "exceptionDetails": {"text": "Uncaught", "exception": {"description": "TypeError: x"}},
                    },
                }
            )
        )
        with self.assertRaises(Ended) as caught:
            self.evaluate(session)
        self.assertEqual((caught.exception.outcome, caught.exception.detail), ("exception", "TypeError: x"))

    def test_no_reply_within_the_deadline(self):
        session, _ = self.session(lambda m: None)
        with mock.patch.object(reads_mod, "DEADLINE_S", 0.3), self.assertRaises(Ended) as caught:
            self.evaluate(session)
        self.assertEqual(caught.exception.outcome, "deadline")
        self.assertLess(self.audit()[-2]["durationMs"], 2000)

    def test_an_unexpected_close_ends_the_run(self):
        session, _ = self.session(lambda m: frame(0x8, b"\x03\xe9"))
        with self.assertRaises(Ended) as caught:
            self.evaluate(session)
        self.assertEqual(caught.exception.outcome, "closed")

    def test_pings_and_events_while_waiting(self):
        def script(m):
            return (frame(OP_PING, b"p")
                    + text({"method": "Runtime.consoleAPICalled", "params": {"args": [{"value": "account name"}]}})
                    + text({"method": "Runtime.executionContextCreated", "params": {"context": {"id": 1, "name": ""}}})
                    + text({"id": m["id"], "result": {}}))

        session, _ = self.session(script, level="N1")
        _, events = session.send("Runtime.enable", {}, read="enable")
        self.assertEqual([e["method"] for e in events], ["Runtime.consoleAPICalled", "Runtime.executionContextCreated"])
        self.assertNotIn("params", events[0], "console events are counted, not kept")
        self.assertEqual(events[1]["params"]["context"]["id"], 1)

    def test_a_forbidden_message_is_never_sent(self):
        session, peer = self.session(lambda m: text({"id": m["id"], "result": {}}))
        with self.assertRaisesRegex(Refused, "never allowed"):
            session.send("Page.reload", {})
        with self.assertRaisesRegex(Refused, "not allowed at N0"):
            session.send("Runtime.enable", {})
        self.assertEqual(peer.received, [])
        self.assertEqual(self.audit(), [])

    def test_calls_only_on_kept_objects(self):
        session, peer = self.session(lambda m: text({"id": m["id"], "result": {}}), level="N1")
        with self.assertRaisesRegex(Refused, "kept in this session"):
            session.send("Runtime.callFunctionOn", {"objectId": "9.9.9", "functionDeclaration": "function () {}",
                                                    "returnByValue": True, "silent": True})
        self.assertEqual(peer.received, [])

    def test_opens_once(self):
        session, _ = self.session(lambda m: None)
        with self.assertRaisesRegex(Refused, "never reconnects"):
            session.open()

    def test_listings_and_references_only_on_kept_objects(self):
        session, peer = self.session(lambda m: text({"id": m["id"], "result": {}}), level="N1")
        with self.assertRaisesRegex(Refused, "kept in this session"):
            session.send("Runtime.getProperties", {"objectId": "9.9.9", "ownProperties": True,
                                                   "accessorPropertiesOnly": False, "generatePreview": False})
        session.kept["doc"] = "1.1.1"
        with self.assertRaisesRegex(Refused, "argument by reference"):
            session.send(
                "Runtime.callFunctionOn",
                {
                    "objectId": "1.1.1",
                    "functionDeclaration": "function () {}",
                    "returnByValue": True,
                    "silent": True,
                    "arguments": [{"objectId": "9.9.9"}],
                },
            )
        self.assertEqual(peer.received, [])

    def test_an_event_and_a_thrown_function_keep_only_the_length(self):
        replies = iter(
            [
                text(
                    {
                        "method": "Runtime.executionContextCreated",
                        "params": {"context": {"id": 1, "auxData": remote("function")}},
                    }
                )
                + text({"id": 1, "result": {}}),
                text(
                    {
                        "id": 2,
                        "result": {
                            "result": remote("function", "o.1"),
                            "exceptionDetails": {"text": "Uncaught", "exception": remote("function", "o.2")},
                        },
                    }
                ),
            ]
        )
        session, _ = self.session(lambda m: next(replies), level="N1")
        _, events = session.send("Runtime.enable", {}, read="enable")
        self.assertEqual(events[0]["params"]["context"]["auxData"],
                         {"type": "function", "className": "Function", "descriptionChars": len(SOURCE)})
        with self.assertRaises(Ended) as caught:
            session.send("Runtime.disable", {}, read="disable")
        self.assertEqual(caught.exception.detail, f"a function was thrown ({len(SOURCE)} chars of text)")
        self.assertNotIn("client's own code", json.dumps(self.audit()))


def chain_script(msg):
    if msg["method"] == "Runtime.evaluate":
        return text(
            {"id": msg["id"], "result": {"result": {"type": "object", "className": "Object", "objectId": "o.wrapper"}}}
        )
    if msg["method"] == "Runtime.getProperties":
        return listing_reply(msg)
    if msg["method"] == "Runtime.callFunctionOn":
        return value_reply(msg, {"tables": 1}, cost=0.3)
    return text({"id": msg["id"], "result": {}})


class ChainTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = RunFolder(self.dir.name)
        self.shown = []

    def follow(self, reads):
        peer = Peer(chain_script)
        self.addCleanup(peer.stop)
        session = GuardedSession("127.0.0.1", 1, TARGET, "N1", self.folder, "t")
        session.sock, session.opened = peer.client, True
        session.open = lambda: None
        code = reads_mod._read_all(
            session, None, plan({"level": "N1", "reads": reads}, "N1"), self.folder, "t", self.shown.append
        )
        return code, peer.received

    def records(self, name):
        with open(os.path.join(self.dir.name, name)) as f:
            return f.read()

    def test_each_read_keeps_one_value_and_no_function_text(self):
        code, sent = self.follow(
            CHAIN
            + [
                {"name": "shape", "on": "list", "refs": ["scopes"], "function": "function (s) {}"},
                {"name": "vars", "properties": "first"},
            ]
        )
        self.assertEqual(code, 0, self.shown)
        self.assertEqual([m["method"] for m in sent], ["Runtime.evaluate"] + ["Runtime.getProperties"] * 4
                         + ["Runtime.callFunctionOn", "Runtime.getProperties", "Runtime.releaseObjectGroup"])
        self.assertEqual([m["params"]["objectId"] for m in sent if m["method"] == "Runtime.getProperties"],
                         ["o.wrapper", "o.push", "o.target", "o.scopes", "o.closure"])
        call = sent[5]["params"]
        self.assertEqual((call["objectId"], call["arguments"]), ("o.wrapper", [{"objectId": "o.scopes"}]))

        values = {
            r["read"]: r["value"] for r in map(json.loads, self.records("results.jsonl").splitlines()) if "read" in r
        }
        self.assertEqual(
            values["target"]["internal"]["names"],
            {
                "[[Prototype]]": f"function:{len(SOURCE)}",
                "[[TargetFunction]]": f"function:{len(SOURCE)}",
                "[[BoundThis]]": "null",
            },
        )
        self.assertEqual(values["target"]["kept"], "function")
        self.assertEqual(values["first"]["own"]["names"], {"0": "scope:Closure", "1": "scope:Global"})
        self.assertEqual(values["first"]["kept"], "scope:Closure")
        self.assertEqual(values["vars"], {"own": {"count": 3, "kinds": {"function": 1, "string": 1, "accessor": 1}},
                                          "internal": {"count": 0, "kinds": {}}})
        self.assertEqual(values["shape"], {"tables": 1})
        for where in (self.records("results.jsonl"), self.records("audit.jsonl"), "\n".join(self.shown)):
            self.assertNotIn("client's own code", where)
            self.assertNotIn("a name", where)
        self.assertNotIn("arrive", self.records("results.jsonl"))

    def test_nothing_to_keep_ends_the_run_after_the_release(self):
        code, sent = self.follow(
            CHAIN[:2]
            + [
                {"name": "target", "properties": "fn", "keep": {"internal": "[[Nothing]]"}},
                {"name": "after", "properties": "target"},
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual([m["method"] for m in sent], ["Runtime.evaluate", "Runtime.getProperties",
                                                       "Runtime.getProperties", "Runtime.releaseObjectGroup"])
        last = json.loads(self.records("results.jsonl").splitlines()[-1])
        self.assertEqual((last["end"], last["reason"]), ("missing", "internal [[Nothing]] has no object to keep"))


class RunReadsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.run_dir = os.path.join(self.dir.name, "run")
        patcher = mock.patch.dict(
            os.environ, {"DECKPROBE_LOCK_DIR": self.dir.name, "DECKPROBE_EXCLUSIVE_PROCESS": "deckprobe-none"}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, reads_file):
        path = os.path.join(self.dir.name, "reads.json")
        with open(path, "w") as f:
            json.dump(reads_file, f)
        return path

    def results(self):
        with open(os.path.join(self.run_dir, "results.jsonl")) as f:
            return [json.loads(line) for line in f]

    def run_quietly(self, reads_file, host="127.0.0.1", port=9):
        return run_reads(self.write(reads_file), self.run_dir, "N0", host, port, out=lambda line: None)

    def test_a_refused_file_sends_nothing(self):
        code = self.run_quietly(
            {"reads": [{"name": "ok", "expression": "1"}, {"name": "bad", "method": "Input.dispatchKeyEvent"}]}
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.results()[-1]["end"], "refused")
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "audit.jsonl")))

    def test_a_remote_host_is_refused(self):
        self.assertEqual(self.run_quietly({"reads": [{"name": "ok", "expression": "1"}]}, host="192.168.1.42"), 2)
        self.assertIn("only talks to", self.results()[-1]["reason"])
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "audit.jsonl")))

    def test_a_held_lock_is_refused(self):
        with SessionLock(9, self.dir.name):
            self.assertEqual(self.run_quietly({"reads": [{"name": "ok", "expression": "1"}]}), 2)
        self.assertIn("another probe session", self.results()[-1]["reason"])
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "audit.jsonl")))


class TruncateTest(unittest.TestCase):
    def test_long_strings_are_cut(self):
        cut = truncate({"expression": "x" * 600, "list": ["y" * 513], "n": 5})
        self.assertEqual(cut["expression"], "x" * 512 + "…(+88 chars)")
        self.assertTrue(cut["list"][0].endswith("…(+1 chars)"))
        self.assertEqual(cut["n"], 5)


if __name__ == "__main__":
    unittest.main()
