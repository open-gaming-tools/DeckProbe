"""Guarded probe: run a file of named reads in one session at one level.

A reads file is JSON:

    {"level": "N0", "timeoutMs": 1000, "reads": [
      {"name": "path", "expression": "location.pathname"},
      {"name": "version", "http": "/json/version"}]}

Every read is checked before the session opens, so a file with one refused read sends nothing.
The first failure (error, exception, timeout, oversized reply, closed socket) ends the run:
the socket is closed and nothing is retried.

A function's source text never leaves the session: wherever the protocol attaches it to a reply
or an event, only its length is kept.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import struct
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .audit import RunFolder, utc_now
from .cdp import OP_CLOSE, MessageTooLarge, _ws_handshake, _ws_send, _ws_send_frame, recv_message
from .guard import (
    DEADLINE_S,
    DEFAULT_TIMEOUT_MS,
    LEVELS,
    LIST_INTERVAL_S,
    MAX_RESULT_BYTES,
    OBJECT_GROUP,
    PROPERTY_LISTING,
    SHARED_CONTEXT,
    SLOW_MS,
    Refused,
    SessionLock,
    check_exclusive,
    check_http_path,
    check_level,
    check_message,
    loopback_address,
    shared_context,
    settled_targets,
)

# Events are read past the reply limit (binding payloads can be large), but never kept whole.
MAX_MESSAGE_BYTES = 32 << 20
MAX_DELAY_MS = 60_000
# The earlier name of delayMs, accepted until the next minor version.
EARLIER_DELAY_KEY = "pauseMs"

_FILE_KEYS = {"level", "about", "timeoutMs", "reads"}
_READ_KEYS = {
    "expression": {"name", "expression", "timeoutMs", "awaitPromise", "keep", "delayMs", EARLIER_DELAY_KEY},
    "function": {"name", "function", "on", "refs", "arguments", "awaitPromise", "delayMs", EARLIER_DELAY_KEY},
    "properties": {"name", "properties", "keep", "names", "delayMs", EARLIER_DELAY_KEY},
    "method": {"name", "method", "params", "delayMs", EARLIER_DELAY_KEY},
    "http": {"name", "http", "delayMs", EARLIER_DELAY_KEY},
}
# Where a property listing's kept value comes from: an own property or an internal one by name,
# or an entry of a scope list by position.
_KEEP_FROM = ("own", "internal", "scope")
_LISTS = (("own", "result"), ("internal", "internalProperties"), ("private", "privateProperties"))


class Ended(Exception):
    """The run stopped after something was sent; the session is already closed."""

    def __init__(self, outcome: str, detail: str = ""):
        super().__init__(f"{outcome}: {detail}" if detail else outcome)
        self.outcome = outcome
        self.detail = detail


@dataclass
class Read:
    name: str
    kind: str
    method: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    on: Optional[str] = None
    refs: List[str] = field(default_factory=list)
    keep: Optional[Tuple[str, str]] = None
    names: bool = False
    delay_ms: int = 0


def measured_expression(expression: str, await_promise: bool = False) -> str:
    # The cost is taken inside the client, so it is the client's time and not the round trip.
    head = "(async () => {" if await_promise else "(() => {"
    prefix = "await " if await_promise else ""
    return (
        f"{head} const __deckprobe_t0 = performance.now(); const __deckprobe_value = {prefix}(\n"
        f"{expression}\n"
        "); return { value: __deckprobe_value, costMs: performance.now() - __deckprobe_t0 }; })()"
    )


def measured_function(declaration: str, await_promise: bool = False, wrapped: bool = True,
                      wrapped_refs: Tuple[bool, ...] = ()) -> str:
    # An expression keeps its {value, costMs}, so `this` and each argument from such a read are
    # unwrapped to the value; an object a property listing kept is passed as it is.
    head = "async function (...args) {" if await_promise else "function (...args) {"
    prefix = "await " if await_promise else ""
    unwrap = [i for i, w in enumerate(wrapped_refs) if w]
    args = f"args.map((a, i) => {json.dumps(unwrap)}.includes(i) ? a.value : a)" if unwrap else "args"
    return (
        f"{head} const __deckprobe_t0 = performance.now(); const __deckprobe_value = {prefix}(\n"
        f"{declaration}\n"
        f").apply({'this.value' if wrapped else 'this'}, {args}); return {{ value: __deckprobe_value, "
        f"costMs: performance.now() - __deckprobe_t0{', keptCostMs: this.costMs' if wrapped else ''} }}; }}"
    )


def without_function_text(value: Any) -> Any:
    """A copy of a protocol value where each function's source text is replaced by its length."""
    if isinstance(value, list):
        return [without_function_text(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {k: without_function_text(v) for k, v in value.items()}
    if out.get("type") == "function" and isinstance(out.get("description"), str):
        out["descriptionChars"] = len(out.pop("description"))
    return out


def _kind(entry: Dict[str, Any], chars: bool = False) -> str:
    if entry.get("wasThrown"):
        return "thrown"
    value = entry.get("value")
    if not isinstance(value, dict):
        return "accessor" if "get" in entry or "set" in entry else "none"
    kind = value.get("subtype") or value.get("type") or "?"
    if kind == "internal#scope":
        # "Closure (name)": the kind of scope is kept, the function's name is not.
        return "scope:" + str(value.get("description", "")).split(" (")[0]
    if chars and value.get("type") == "function":
        return f"function:{value.get('descriptionChars', 0)}"
    return kind


def property_summary(listing: Dict[str, Any], names: bool = False) -> Dict[str, Any]:
    """Counts and kinds of a property listing, names only when asked; never a property's value."""
    summary: Dict[str, Any] = {}
    for group, key in _LISTS:
        entries = listing.get(key) or []
        if group == "private" and not entries:
            continue
        kinds: Dict[str, int] = {}
        for entry in entries:
            kind = _kind(entry)
            kinds[kind] = kinds.get(kind, 0) + 1
        summary[group] = {"count": len(entries), "kinds": kinds}
        if names:
            summary[group]["names"] = {str(e.get("name")): _kind(e, chars=True) for e in entries}
    return summary


def _picked(listing: Dict[str, Any], where: str, which: str) -> Optional[Dict[str, Any]]:
    entries = listing.get("internalProperties" if where == "internal" else "result") or []
    for entry in entries:
        value = entry.get("value")
        if entry.get("name") != which or not isinstance(value, dict) or not value.get("objectId"):
            continue
        if where == "scope" and value.get("subtype") != "internal#scope":
            return None
        return value
    return None


def _keep_from(name: str, raw: Any) -> Tuple[str, str]:
    if not isinstance(raw, dict) or len(raw) != 1 or next(iter(raw)) not in _KEEP_FROM:
        raise Refused(
            f'read {name!r}: keep one value, as {{"own": name}}, {{"internal": name}} or {{"scope": position}}'
        )
    where, which = next(iter(raw.items()))
    if where == "scope":
        if isinstance(which, bool) or not isinstance(which, int) or which < 0:
            raise Refused(f"read {name!r}: a scope is kept by its position, from 0")
        return where, str(which)
    if not isinstance(which, str) or not which:
        raise Refused(f"read {name!r}: keep {where} needs a property name")
    return where, which


def plan(reads_file: Any, level: str) -> List[Read]:
    """Turn a reads file into CDP messages, checking every one of them. Raises Refused."""
    reads = _checked_file(reads_file, level)
    timeout = reads_file.get("timeoutMs", DEFAULT_TIMEOUT_MS)
    planned: List[Read] = []
    # Each kept read, and whether it holds an expression's {value, costMs} rather than the object.
    kept: Dict[str, bool] = {}
    for raw in reads:
        read = _new_read(raw, planned)
        _PLANNERS[read.kind](read, raw, kept, timeout)
        if read.kind != "http":
            _check_read(level, read)
        planned.append(read)
    return planned


def _checked_file(reads_file: Any, level: str) -> List[Any]:
    check_level(level)
    if not isinstance(reads_file, dict):
        raise Refused("a reads file is a JSON object with a 'reads' list")
    extra = sorted(set(reads_file) - _FILE_KEYS)
    if extra:
        raise Refused(f"unknown keys in the reads file: {', '.join(extra)}")
    _check_declared(reads_file.get("level"), level)
    reads = reads_file.get("reads")
    if not isinstance(reads, list) or not reads:
        raise Refused("the file has no reads")
    return reads


def _check_declared(declared: Any, level: str) -> None:
    if declared is not None and declared != level:
        raise Refused(f"the file is written for {declared}, but --level is {level}")
    if LEVELS.index(level) >= 2 and declared != level:
        raise Refused(f"{level} must also be declared in the reads file")


def _new_read(raw: Any, planned: List[Read]) -> Read:
    name = raw.get("name") if isinstance(raw, dict) else None
    if not isinstance(name, str) or not name:
        raise Refused("every read needs a name")
    if any(r.name == name for r in planned):
        raise Refused(f"two reads are named {name!r}")
    kinds = [k for k in _READ_KEYS if k in raw]
    if len(kinds) != 1:
        raise Refused(f"read {name!r}: give exactly one of {', '.join(_READ_KEYS)}")
    extra = sorted(set(raw) - _READ_KEYS[kinds[0]])
    if extra:
        raise Refused(f"read {name!r}: unknown keys {', '.join(extra)}")
    return Read(name=name, kind=kinds[0], delay_ms=_delay(name, raw.get("delayMs", raw.get(EARLIER_DELAY_KEY, 0))))


def _delay(name: str, delay: Any) -> int:
    if isinstance(delay, bool) or not isinstance(delay, int) or not 0 <= delay <= MAX_DELAY_MS:
        raise Refused(f"read {name!r}: delayMs goes from 0 to {MAX_DELAY_MS}")
    return delay


def _plan_expression(read: Read, raw: Dict[str, Any], kept: Dict[str, bool], timeout: Any) -> None:
    keep = bool(raw.get("keep"))
    awaited = bool(raw.get("awaitPromise"))
    read.method = "Runtime.evaluate"
    read.params = {
        "expression": measured_expression(str(raw["expression"]), awaited),
        "returnByValue": not keep,
        "silent": True,
        "timeout": raw.get("timeoutMs", timeout),
    }
    if awaited:
        read.params["awaitPromise"] = True
    if keep:
        read.params["objectGroup"] = OBJECT_GROUP
        kept[read.name] = True


def _plan_function(read: Read, raw: Dict[str, Any], kept: Dict[str, bool], _timeout: Any) -> None:
    read.on, read.refs = _kept_target(read.name, raw.get("on"), "on", kept), _kept_refs(read.name, raw, kept)
    awaited = bool(raw.get("awaitPromise"))
    read.method = "Runtime.callFunctionOn"
    read.params = {
        "objectId": f"<{read.on}>",
        "functionDeclaration": measured_function(str(raw["function"]), awaited, kept[read.on],
                                                 tuple(kept[r] for r in read.refs)),
        "returnByValue": True,
        "silent": True,
    }
    arguments = raw.get("arguments", [])
    if not isinstance(arguments, list):
        raise Refused(f"read {read.name!r}: arguments is a list of JSON values")
    # Objects by reference come first, in the order of 'refs'; the session fills in their ids.
    passed = [{"objectId": f"<{r}>"} for r in read.refs] + [{"value": a} for a in arguments]
    if passed:
        read.params["arguments"] = passed
    if awaited:
        read.params["awaitPromise"] = True


def _kept_target(name: str, on: Any, key: str, kept: Dict[str, bool]) -> str:
    if on not in kept:
        raise Refused(f"read {name!r}: {key!r} must name an earlier read with keep")
    return on


def _kept_refs(name: str, raw: Dict[str, Any], kept: Dict[str, bool]) -> List[str]:
    refs = raw.get("refs", [])
    if not isinstance(refs, list) or not all(isinstance(r, str) and r in kept for r in refs):
        raise Refused(f"read {name!r}: 'refs' lists earlier reads with keep")
    return refs


def _plan_properties(read: Read, raw: Dict[str, Any], kept: Dict[str, bool], _timeout: Any) -> None:
    read.on = _kept_target(read.name, raw.get("properties"), "properties", kept)
    read.method = "Runtime.getProperties"
    read.params = {"objectId": f"<{read.on}>", **PROPERTY_LISTING}
    read.names = raw.get("names", False)
    if not isinstance(read.names, bool):
        raise Refused(f"read {read.name!r}: names is true or false")
    if "keep" in raw:
        read.keep = _keep_from(read.name, raw["keep"])
        kept[read.name] = False


def _plan_method(read: Read, raw: Dict[str, Any], kept: Dict[str, bool], _timeout: Any) -> None:
    read.method = str(raw["method"])
    read.params = raw.get("params") or {}
    if read.method in ("Runtime.evaluate", "Runtime.callFunctionOn"):
        raise Refused(
            f"read {read.name!r}: write {read.method} as an expression or a function, so its cost is measured"
        )
    if read.method == "Runtime.getProperties":
        raise Refused(f"read {read.name!r}: write Runtime.getProperties as a properties read, so its reply is reduced")
    if read.method == "Runtime.releaseObjectGroup":
        kept.clear()


def _plan_http(read: Read, raw: Dict[str, Any], _kept: Dict[str, bool], _timeout: Any) -> None:
    check_http_path(raw["http"])
    read.method = f"GET {raw['http']}"


_PLANNERS: Dict[str, Callable[[Read, Dict[str, Any], Dict[str, bool], Any], None]] = {
    "expression": _plan_expression,
    "function": _plan_function,
    "properties": _plan_properties,
    "method": _plan_method,
    "http": _plan_http,
}


def _check_read(level: str, read: Read) -> None:
    try:
        check_message(level, read.method, read.params)
    except Refused as e:
        raise Refused(f"read {read.name!r}: {e}") from None


class Endpoint:
    """The debugger's HTTP side, read at most once a second."""

    def __init__(self, address: str, port: int, folder: RunFolder, run: str,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.address, self.port, self.folder, self.run = address, port, folder, run
        self.clock, self.sleep = clock, sleep
        self._last: Optional[float] = None

    def get(self, path: str) -> Any:
        check_http_path(path)
        self._space_out()
        sent_at, start = utc_now(), time.monotonic()
        record = {"ts": sent_at, "run": self.run, "kind": "http", "method": f"GET {path}", "outcome": "ok"}
        try:
            data = self._fetch(path, record)
        finally:
            record["durationMs"] = _ms(start)
            self.folder.audit(**record)
        if path == "/json/list":
            self.folder.targets(self.run, data)
        return data

    def _space_out(self) -> None:
        if self._last is not None:
            left = LIST_INTERVAL_S - (self.clock() - self._last)
            if left > 0:
                self.sleep(left)
        self._last = self.clock()

    def _fetch(self, path: str, record: Dict[str, Any]) -> Any:
        conn = http.client.HTTPConnection(self.address, self.port, timeout=5)
        record["replyBytes"] = None
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read(1 << 20)
            record["replyBytes"] = len(body)
            if resp.status != 200:
                raise ValueError(f"HTTP {resp.status}")
            return json.loads(body)
        except (OSError, http.client.HTTPException, ValueError) as e:
            record.update(outcome="error", error=str(e) or type(e).__name__)
            raise Ended("unreachable", f"GET {path}: {record['error']}") from None
        finally:
            conn.close()


@dataclass
class _Exchange:
    """One message and what came of it. Anything left uncaught counts as an interruption."""

    msg_id: int
    method: str
    params: Dict[str, Any]
    read: Optional[str]
    outcome: str = "interrupted"
    detail: str = "stopped from the keyboard"
    size: Optional[int] = None
    reply: Optional[Dict[str, Any]] = None
    events: List[Dict[str, Any]] = field(default_factory=list)


class GuardedSession:
    """One WebSocket to one target, opened once. Every message is checked against the level
    before it is sent and audited after; the first failure closes the socket for good."""

    def __init__(self, address: str, port: int, target: Dict[str, Any], level: str, folder: RunFolder, run: str):
        self.address, self.port, self.target = address, port, target
        self.level, self.folder, self.run = check_level(level), folder, run
        self.sock: Optional[socket.socket] = None
        self.opened = False
        self.ended: Optional[str] = None
        self.kept: Dict[str, str] = {}
        self.next_id = 1

    def _record(self, **fields: Any) -> Dict[str, Any]:
        return {"run": self.run, "target": {"id": self.target.get("id"), "type": self.target.get("type")}, **fields}

    def open(self) -> None:
        if self.opened:
            raise Refused("a probe session opens once and never reconnects")
        self.opened = True
        path = urlsplit(self.target.get("webSocketDebuggerUrl") or "").path
        if not path.startswith("/devtools/"):
            raise Refused("the target has no debugger address")
        sent_at, start = utc_now(), time.monotonic()
        try:
            # The listing's host is ignored: the socket goes to the address the loopback check chose.
            self.sock = _ws_handshake(self.address, self.port, path)
        except (OSError, RuntimeError) as e:
            self.ended = "unreachable"
            self.folder.audit(**self._record(ts=sent_at, kind="ws", method="open", durationMs=_ms(start),
                                             outcome="unreachable", error=str(e)))
            raise Ended("unreachable", str(e)) from None
        self.folder.audit(**self._record(ts=sent_at, kind="ws", method="open", durationMs=_ms(start), outcome="ok"))

    def send(
        self, method: str, params: Dict[str, Any], read: Optional[str] = None
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        self._check_send(method, params)
        exchange = _Exchange(self.next_id, method, params, read)
        self.next_id += 1
        sent_at, start = utc_now(), time.monotonic()
        try:
            self._exchange(exchange, start)
        finally:
            self._finish(exchange, sent_at, start)
        if exchange.outcome != "ok":
            raise Ended(exchange.outcome, exchange.detail)
        self._remember(exchange)
        return exchange.reply, exchange.events

    def _check_send(self, method: str, params: Dict[str, Any]) -> None:
        if self.sock is None or self.ended:
            raise Ended(self.ended or "closed", "the session is not open")
        check_message(self.level, method, params)
        kept = set(self.kept.values())
        if method in ("Runtime.callFunctionOn", "Runtime.getProperties") and params.get("objectId") not in kept:
            raise Refused(f"{method} only runs on an object kept in this session")
        if any(a["objectId"] not in kept for a in params.get("arguments", []) if "objectId" in a):
            raise Refused("an argument by reference must be an object kept in this session")

    def _exchange(self, ex: _Exchange, start: float) -> None:
        try:
            _ws_send(self.sock, json.dumps({"id": ex.msg_id, "method": ex.method, "params": ex.params}))
            reply, ex.size = self._await(ex.msg_id, start + DEADLINE_S, start, ex.events)
            ex.reply = without_function_text(reply)
            ex.outcome, ex.detail = _outcome(ex.reply, ex.size)
        except socket.timeout:
            ex.outcome, ex.detail = "deadline", f"no reply within {DEADLINE_S:.0f} s"
        except MessageTooLarge as e:
            ex.outcome, ex.detail, ex.size = "too-large", str(e), e.size
        except json.JSONDecodeError as e:
            ex.outcome, ex.detail = "error", f"reply is not JSON: {e}"
        except OSError as e:
            ex.outcome, ex.detail = "closed", str(e) or type(e).__name__

    def _finish(self, ex: _Exchange, sent_at: str, start: float) -> None:
        record = self._record(ts=sent_at, kind="cdp", id=ex.msg_id, read=ex.read, method=ex.method, params=ex.params,
                              replyBytes=ex.size, durationMs=_ms(start), outcome=ex.outcome)
        record.update(_cost_fields(ex))
        if ex.detail:
            record["error"] = ex.detail
        if ex.events:
            record["events"] = len(ex.events)
        self.folder.audit(**record)
        if ex.outcome != "ok":
            self.ended = ex.outcome
            self.close()

    def _remember(self, ex: _Exchange) -> None:
        if ex.method == "Runtime.evaluate" and ex.params.get("objectGroup") and ex.read:
            self.kept[ex.read] = ex.reply["result"]["result"].get("objectId")
        elif ex.method == "Runtime.releaseObjectGroup":
            self.kept.clear()

    def _await(
        self, msg_id: int, deadline: float, start: float, events: List[Dict[str, Any]]
    ) -> Tuple[Dict[str, Any], int]:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout()
            self.sock.settimeout(left)
            raw = recv_message(self.sock, MAX_MESSAGE_BYTES)
            msg = json.loads(raw)
            if msg.get("id") == msg_id:
                return msg, len(raw)
            if "method" in msg:
                events.append(_event(msg, len(raw), _ms(start)))

    def close(self) -> None:
        if self.sock is None:
            return
        sock, self.sock = self.sock, None
        try:
            sock.settimeout(1.0)
            _ws_send_frame(sock, OP_CLOSE, struct.pack(">H", 1000))
        except OSError:
            pass
        finally:
            sock.close()
        self.ended = self.ended or "closed"
        self.folder.audit(**self._record(ts=utc_now(), kind="ws", method="close", outcome="ok"))


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


def _value(reply: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    # A property listing's result is a list, with no measured value in it.
    result = ((reply or {}).get("result") or {}).get("result")
    value = result.get("value") if isinstance(result, dict) else None
    return value if isinstance(value, dict) else {}


def _cost_fields(ex: _Exchange) -> Dict[str, Any]:
    cost = _value(ex.reply).get("costMs") if ex.outcome == "ok" else None
    if isinstance(cost, (int, float)):
        return {"costMs": round(cost, 3), "slow": cost > SLOW_MS}
    return {}


def _outcome(reply: Dict[str, Any], size: int) -> Tuple[str, str]:
    if size > MAX_RESULT_BYTES:
        return "too-large", f"reply of {size} bytes is over {MAX_RESULT_BYTES}"
    if "error" in reply:
        message = str(reply["error"].get("message", reply["error"]))
        # The CDP timeout answers with this error, not with an exception.
        return ("timeout" if "terminated" in message.lower() else "error"), message
    details = (reply.get("result") or {}).get("exceptionDetails")
    if details:
        return "exception", _exception_text(details)
    return "ok", ""


def _exception_text(details: Dict[str, Any]) -> str:
    exception = details.get("exception") or {}
    if "descriptionChars" in exception:
        return f"a function was thrown ({exception['descriptionChars']} chars of text)"
    return str(exception.get("description") or details.get("text"))[:300]


def _event(msg: Dict[str, Any], size: int, at_ms: float) -> Dict[str, Any]:
    # Console events are counted, never kept: they carry whatever the client logs.
    method, params = msg["method"], msg.get("params") or {}
    event = {"method": method, "bytes": size, "atMs": at_ms}
    if method.startswith("Runtime.executionContext"):
        event["params"] = without_function_text(params)
    elif method == "Runtime.bindingCalled":
        event.update(name=params.get("name"), payloadChars=len(params.get("payload") or ""))
    return event


def run_reads(reads_path: str, run_dir: str, level: str, host: str, port: int,
              title: str = SHARED_CONTEXT, boot_read: bool = False, out: Callable[[str], None] = print) -> int:
    """Run one reads file. Returns 0 when every read ran, 1 when the run ended early, 2 when refused."""
    folder = RunFolder(run_dir)
    run = f"{os.path.splitext(os.path.basename(reads_path))[0]}@{utc_now()}"
    try:
        return _run(reads_path, folder, run, level, host, port, title, boot_read, out)
    except Refused as e:
        folder.result(run=run, end="refused", reason=str(e))
        out(f"refused: {e}")
        return 2
    except Ended as e:
        folder.result(run=run, end=e.outcome, reason=e.detail)
        out(f"ended: {e}")
        return 1
    except KeyboardInterrupt:
        folder.result(run=run, end="interrupted")
        out("interrupted")
        return 130


def _run(reads_path: str, folder: RunFolder, run: str, level: str, host: str, port: int,
         title: str, boot_read: bool, out: Callable[[str], None]) -> int:
    reads = _load(reads_path, level)
    address = loopback_address(host, port)
    check_exclusive()
    with SessionLock(port):
        endpoint = Endpoint(address, port, folder, run)

        def listing() -> List[Dict[str, Any]]:
            return endpoint.get("/json/list")

        targets = listing() if boot_read else settled_targets(listing)
        session = GuardedSession(address, port, shared_context(targets, title), level, folder, run)
        return _read_all(session, endpoint, reads, folder, run, out)


def _load(reads_path: str, level: str) -> List[Read]:
    try:
        with open(reads_path, encoding="utf-8") as f:
            return plan(json.load(f), level)
    except (OSError, ValueError) as e:
        raise Refused(f"cannot read the reads file {reads_path}: {e}") from None


def _resolved(read: Read, kept: Dict[str, str]) -> Dict[str, Any]:
    if read.kind not in ("function", "properties"):
        return read.params
    params = dict(read.params, objectId=kept[read.on])
    if read.refs:
        params["arguments"] = [{"objectId": kept[r]} for r in read.refs] + params["arguments"][len(read.refs):]
    return params


@dataclass
class _Progress:
    current: Optional[str] = None
    slow: int = 0
    missing: Optional[Tuple[str, str]] = None


def _read_all(session: GuardedSession, endpoint: Endpoint, reads: List[Read], folder: RunFolder,
              run: str, out: Callable[[str], None]) -> int:
    progress = _Progress()
    try:
        session.open()
        for read in reads:
            progress.current = read.name
            if not _read_one(session, endpoint, read, folder, run, out, progress):
                break
        _release(session, progress)
    except Ended as e:
        folder.result(run=run, read=progress.current, outcome=e.outcome, error=e.detail)
        folder.result(run=run, end=e.outcome, reason=e.detail)
        out(f"ended at {progress.current!r}: {e}")
        return 1
    finally:
        session.close()
    return _summary(folder, run, len(reads), progress, out)


def _read_one(session: GuardedSession, endpoint: Endpoint, read: Read, folder: RunFolder, run: str,
              out: Callable[[str], None], progress: _Progress) -> bool:
    """Run one read and record it; False when the run stops here."""
    if read.delay_ms:
        time.sleep(read.delay_ms / 1000)
    value, timing, events = _take(session, endpoint, read, progress)
    flagged = any(isinstance(c, (int, float)) and c > SLOW_MS for c in timing.values())
    progress.slow += flagged
    folder.result(**_result_record(run, read.name, value, timing, flagged, events))
    shown = json.dumps(value, ensure_ascii=False)[:120]
    out(f"{'SLOW' if flagged else 'ok':5} {read.name:24} {_shown(timing)}  {shown}")
    return progress.missing is None


def _take(session: GuardedSession, endpoint: Endpoint, read: Read,
          progress: _Progress) -> Tuple[Any, Dict[str, Any], List[Dict[str, Any]]]:
    if read.kind == "http":
        return endpoint.get(read.method.split(" ", 1)[1]), {}, []
    params = _resolved(read, session.kept)
    sent = time.monotonic()
    reply, events = session.send(read.method, params, read=read.name)
    if read.kind == "method":
        return reply.get("result"), {}, events
    if read.kind == "properties":
        return _take_listing(session, read, reply, _ms(sent), progress) + (events,)
    return _take_value(reply, params) + (events,)


def _take_listing(session: GuardedSession, read: Read, reply: Dict[str, Any], round_trip: float,
                  progress: _Progress) -> Tuple[Any, Dict[str, Any]]:
    # Nothing runs in the client to time a listing; the round trip bounds its cost.
    listing = reply.get("result") or {}
    value = property_summary(listing, read.names)
    found = _picked(listing, *read.keep) if read.keep else None
    if found:
        session.kept[read.name] = found["objectId"]
        value["kept"] = _kind({"value": found})
    elif read.keep:
        progress.missing = (read.name, f"{read.keep[0]} {read.keep[1]} has no object to keep")
        value["missing"] = f"{read.keep[0]} {read.keep[1]}"
    return value, {"roundTripMs": round_trip}


def _take_value(reply: Dict[str, Any], params: Dict[str, Any]) -> Tuple[Any, Dict[str, Any]]:
    if params.get("objectGroup"):
        return {"kept": reply["result"]["result"].get("className")}, {}
    measured = _value(reply)
    timing = {"costMs": measured.get("costMs"), "keptCostMs": measured.get("keptCostMs")}
    return measured.get("value"), {k: v for k, v in timing.items() if v is not None}


def _result_record(run: str, name: str, value: Any, timing: Dict[str, Any], flagged: bool,
                   events: List[Dict[str, Any]]) -> Dict[str, Any]:
    record = {"run": run, "read": name, "outcome": "ok", "value": value}
    record.update({k: round(v, 3) if k != "roundTripMs" else v for k, v in timing.items()})
    if "costMs" in timing or "roundTripMs" in timing:
        record["slow"] = flagged
    if events:
        record["events"] = events
    return record


def _shown(timing: Dict[str, Any]) -> str:
    if "costMs" in timing:
        return f"{timing['costMs']:8.2f} ms"
    if "roundTripMs" in timing:
        return f"{timing['roundTripMs']:8.2f} rt"
    return " " * 11


def _release(session: GuardedSession, progress: _Progress) -> None:
    if session.kept:
        progress.current = "(release)"
        session.send("Runtime.releaseObjectGroup", {"objectGroup": OBJECT_GROUP}, read="(release)")


def _summary(folder: RunFolder, run: str, count: int, progress: _Progress, out: Callable[[str], None]) -> int:
    if progress.missing:
        folder.result(run=run, end="missing", reason=progress.missing[1])
        out(f"ended at {progress.missing[0]!r}: missing: {progress.missing[1]}")
        return 1
    folder.result(run=run, end="ok", reads=count, slow=progress.slow)
    out(f"run {run}: {count} reads, {progress.slow} over {SLOW_MS:.0f} ms")
    return 0
