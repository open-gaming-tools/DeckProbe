"""Guarded probe: run a batch of named reads in one session at one level.

A batch file is JSON:

    {"level": "N0", "timeoutMs": 1000, "reads": [
      {"name": "path", "expression": "location.pathname"},
      {"name": "version", "http": "/json/version"}]}

Every read is checked before the session opens, so a batch with one refused read sends nothing.
The first failure (error, exception, timeout, oversized reply, closed socket) ends the batch:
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
    check_http_path,
    check_level,
    check_message,
    check_no_hub,
    loopback_address,
    shared_context,
    wait_until_settled,
)

# Events are read past the reply limit (binding payloads can be large), but never kept whole.
MAX_MESSAGE_BYTES = 32 << 20
MAX_PAUSE_MS = 60_000

_BATCH_KEYS = {"level", "about", "timeoutMs", "reads"}
_READ_KEYS = {
    "expression": {"name", "expression", "timeoutMs", "awaitPromise", "keep", "pauseMs"},
    "function": {"name", "function", "on", "refs", "arguments", "awaitPromise", "pauseMs"},
    "properties": {"name", "properties", "keep", "names", "pauseMs"},
    "method": {"name", "method", "params", "pauseMs"},
    "http": {"name", "http", "pauseMs"},
}
# Where a property listing's kept value comes from: an own property or an internal one by name,
# or an entry of a scope list by position.
_KEEP_FROM = ("own", "internal", "scope")
_LISTS = (("own", "result"), ("internal", "internalProperties"), ("private", "privateProperties"))


class Ended(Exception):
    """The batch stopped after something was sent; the session is already closed."""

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
    pause_ms: int = 0


def measured_expression(expression: str, await_promise: bool = False) -> str:
    # The cost is taken inside the client, so it is the client's time and not the round trip.
    head = "(async () => {" if await_promise else "(() => {"
    wait = "await " if await_promise else ""
    return (
        f"{head} const __shProbe_t0 = performance.now(); const __shProbe_value = {wait}(\n"
        f"{expression}\n"
        "); return { value: __shProbe_value, costMs: performance.now() - __shProbe_t0 }; })()"
    )


def measured_function(declaration: str, await_promise: bool = False, wrapped: bool = True,
                      wrapped_refs: Tuple[bool, ...] = ()) -> str:
    # An expression keeps its {value, costMs}, so `this` and each argument from such a read are
    # unwrapped to the value; an object a property listing kept is passed as it is.
    head = "async function (...args) {" if await_promise else "function (...args) {"
    wait = "await " if await_promise else ""
    unwrap = [i for i, w in enumerate(wrapped_refs) if w]
    args = f"args.map((a, i) => {json.dumps(unwrap)}.includes(i) ? a.value : a)" if unwrap else "args"
    return (
        f"{head} const __shProbe_t0 = performance.now(); const __shProbe_value = {wait}(\n"
        f"{declaration}\n"
        f").apply({'this.value' if wrapped else 'this'}, {args}); return {{ value: __shProbe_value, "
        f"costMs: performance.now() - __shProbe_t0{', keptCostMs: this.costMs' if wrapped else ''} }}; }}"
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
        raise Refused(f"read {name!r}: keep one value, as {{\"own\": name}}, {{\"internal\": name}} or {{\"scope\": position}}")
    where, which = next(iter(raw.items()))
    if where == "scope":
        if isinstance(which, bool) or not isinstance(which, int) or which < 0:
            raise Refused(f"read {name!r}: a scope is kept by its position, from 0")
        return where, str(which)
    if not isinstance(which, str) or not which:
        raise Refused(f"read {name!r}: keep {where} needs a property name")
    return where, which


def plan(batch: Any, level: str) -> List[Read]:
    """Turn a batch into CDP messages, checking every one of them. Raises Refused."""
    check_level(level)
    if not isinstance(batch, dict):
        raise Refused("a batch is a JSON object with a 'reads' list")
    extra = sorted(set(batch) - _BATCH_KEYS)
    if extra:
        raise Refused(f"unknown batch keys: {', '.join(extra)}")
    declared = batch.get("level")
    if declared is not None and declared != level:
        raise Refused(f"the batch is written for {declared}, but --level is {level}")
    if LEVELS.index(level) >= 2 and declared != level:
        raise Refused(f"{level} must also be declared in the batch file")
    timeout = batch.get("timeoutMs", DEFAULT_TIMEOUT_MS)
    reads = batch.get("reads")
    if not isinstance(reads, list) or not reads:
        raise Refused("the batch has no reads")

    planned: List[Read] = []
    # Each kept read, and whether it holds an expression's {value, costMs} rather than the object.
    kept: Dict[str, bool] = {}
    for raw in reads:
        name = raw.get("name") if isinstance(raw, dict) else None
        if not isinstance(name, str) or not name:
            raise Refused("every read needs a name")
        if any(r.name == name for r in planned):
            raise Refused(f"two reads are named {name!r}")
        kinds = [k for k in _READ_KEYS if k in raw]
        if len(kinds) != 1:
            raise Refused(f"read {name!r}: give exactly one of {', '.join(_READ_KEYS)}")
        kind = kinds[0]
        extra = sorted(set(raw) - _READ_KEYS[kind])
        if extra:
            raise Refused(f"read {name!r}: unknown keys {', '.join(extra)}")
        pause = raw.get("pauseMs", 0)
        if isinstance(pause, bool) or not isinstance(pause, int) or not 0 <= pause <= MAX_PAUSE_MS:
            raise Refused(f"read {name!r}: pauseMs goes from 0 to {MAX_PAUSE_MS}")
        read = Read(name=name, kind=kind, pause_ms=pause)
        awaited = bool(raw.get("awaitPromise"))

        if kind == "expression":
            keep = bool(raw.get("keep"))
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
                kept[name] = True
        elif kind == "function":
            read.on = raw.get("on")
            if read.on not in kept:
                raise Refused(f"read {name!r}: 'on' must name an earlier read with keep")
            read.refs = raw.get("refs", [])
            if not isinstance(read.refs, list) or not all(isinstance(r, str) and r in kept for r in read.refs):
                raise Refused(f"read {name!r}: 'refs' lists earlier reads with keep")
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
                raise Refused(f"read {name!r}: arguments is a list of JSON values")
            # Objects by reference come first, in the order of 'refs'; the session fills in their ids.
            passed = [{"objectId": f"<{r}>"} for r in read.refs] + [{"value": a} for a in arguments]
            if passed:
                read.params["arguments"] = passed
            if awaited:
                read.params["awaitPromise"] = True
        elif kind == "properties":
            read.on = raw.get("properties")
            if read.on not in kept:
                raise Refused(f"read {name!r}: 'properties' must name an earlier read with keep")
            read.method = "Runtime.getProperties"
            read.params = {"objectId": f"<{read.on}>", **PROPERTY_LISTING}
            read.names = raw.get("names", False)
            if not isinstance(read.names, bool):
                raise Refused(f"read {name!r}: names is true or false")
            if "keep" in raw:
                read.keep = _keep_from(name, raw["keep"])
                kept[name] = False
        elif kind == "method":
            read.method = str(raw["method"])
            read.params = raw.get("params") or {}
            if read.method in ("Runtime.evaluate", "Runtime.callFunctionOn"):
                raise Refused(f"read {name!r}: write {read.method} as an expression or a function, so its cost is measured")
            if read.method == "Runtime.getProperties":
                raise Refused(f"read {name!r}: write Runtime.getProperties as a properties read, so its reply is reduced")
            if read.method == "Runtime.releaseObjectGroup":
                kept.clear()
        else:
            check_http_path(raw["http"])
            read.method = f"GET {raw['http']}"

        if kind != "http":
            try:
                check_message(level, read.method, read.params)
            except Refused as e:
                raise Refused(f"read {name!r}: {e}") from None
        planned.append(read)
    return planned


class Endpoint:
    """The debugger's HTTP side, read at most once a second."""

    def __init__(self, address: str, port: int, folder: RunFolder, batch: str,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.address, self.port, self.folder, self.batch = address, port, folder, batch
        self.clock, self.sleep = clock, sleep
        self._last: Optional[float] = None

    def get(self, path: str) -> Any:
        check_http_path(path)
        if self._last is not None:
            wait = LIST_INTERVAL_S - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()
        sent_at, start = utc_now(), time.monotonic()
        outcome, size, detail = "ok", None, None
        conn = http.client.HTTPConnection(self.address, self.port, timeout=5)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read(1 << 20)
            size = len(body)
            if resp.status != 200:
                raise ValueError(f"HTTP {resp.status}")
            data = json.loads(body)
        except (OSError, http.client.HTTPException, ValueError) as e:
            outcome, detail = "error", str(e) or type(e).__name__
            raise Ended("unreachable", f"GET {path}: {detail}") from None
        finally:
            conn.close()
            record = {"ts": sent_at, "batch": self.batch, "kind": "http", "method": f"GET {path}",
                      "replyBytes": size, "durationMs": _ms(start), "outcome": outcome}
            if detail:
                record["error"] = detail
            self.folder.audit(**record)
        if path == "/json/list":
            self.folder.targets(self.batch, data)
        return data


class GuardedSession:
    """One WebSocket to one target, opened once. Every message is checked against the level
    before it is sent and audited after; the first failure closes the socket for good."""

    def __init__(self, address: str, port: int, target: Dict[str, Any], level: str, folder: RunFolder, batch: str):
        self.address, self.port, self.target = address, port, target
        self.level, self.folder, self.batch = check_level(level), folder, batch
        self.sock: Optional[socket.socket] = None
        self.opened = False
        self.ended: Optional[str] = None
        self.kept: Dict[str, str] = {}
        self.next_id = 1

    def _record(self, **fields: Any) -> Dict[str, Any]:
        return {"batch": self.batch, "target": {"id": self.target.get("id"), "type": self.target.get("type")}, **fields}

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

    def send(self, method: str, params: Dict[str, Any], read: Optional[str] = None) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        if self.sock is None or self.ended:
            raise Ended(self.ended or "closed", "the session is not open")
        check_message(self.level, method, params)
        kept = set(self.kept.values())
        if method in ("Runtime.callFunctionOn", "Runtime.getProperties") and params.get("objectId") not in kept:
            raise Refused(f"{method} only runs on an object kept in this session")
        refs = [a["objectId"] for a in params.get("arguments", []) if "objectId" in a]
        if any(r not in kept for r in refs):
            raise Refused("an argument by reference must be an object kept in this session")
        msg_id, self.next_id = self.next_id, self.next_id + 1
        sent_at, start = utc_now(), time.monotonic()
        outcome, detail, size, reply = "ok", "", None, None
        events: List[Dict[str, Any]] = []
        try:
            _ws_send(self.sock, json.dumps({"id": msg_id, "method": method, "params": params}))
            reply, size = self._await(msg_id, start + DEADLINE_S, start, events)
            reply = without_function_text(reply)
            outcome, detail = _outcome(reply, size)
        except socket.timeout:
            outcome, detail = "deadline", f"no reply within {DEADLINE_S:.0f} s"
        except MessageTooLarge as e:
            outcome, detail, size = "too-large", str(e), e.size
        except json.JSONDecodeError as e:
            outcome, detail = "error", f"reply is not JSON: {e}"
        except OSError as e:
            outcome, detail = "closed", str(e) or type(e).__name__
        except KeyboardInterrupt:
            outcome, detail = "interrupted", "stopped by the operator"
            raise
        finally:
            record = self._record(ts=sent_at, kind="cdp", id=msg_id, read=read, method=method, params=params,
                                  replyBytes=size, durationMs=_ms(start), outcome=outcome)
            cost = _value(reply).get("costMs") if outcome == "ok" else None
            if isinstance(cost, (int, float)):
                record.update(costMs=round(cost, 3), slow=cost > SLOW_MS)
            if detail:
                record["error"] = detail
            if events:
                record["events"] = len(events)
            self.folder.audit(**record)
            if outcome != "ok":
                self.ended = outcome
                self.close()
        if outcome != "ok":
            raise Ended(outcome, detail)
        if method == "Runtime.evaluate" and params.get("objectGroup") and read:
            self.kept[read] = reply["result"]["result"].get("objectId")
        elif method == "Runtime.releaseObjectGroup":
            self.kept.clear()
        return reply, events

    def _await(self, msg_id: int, deadline: float, start: float, events: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], int]:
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


def _outcome(reply: Dict[str, Any], size: int) -> Tuple[str, str]:
    if size > MAX_RESULT_BYTES:
        return "too-large", f"reply of {size} bytes is over {MAX_RESULT_BYTES}"
    if "error" in reply:
        message = str(reply["error"].get("message", reply["error"]))
        # The CDP timeout answers with this error, not with an exception.
        return ("timeout" if "terminated" in message.lower() else "error"), message
    details = (reply.get("result") or {}).get("exceptionDetails")
    if details:
        exception = details.get("exception") or {}
        if "descriptionChars" in exception:
            return "exception", f"a function was thrown ({exception['descriptionChars']} chars of text)"
        return "exception", str(exception.get("description") or details.get("text"))[:300]
    return "ok", ""


def _event(msg: Dict[str, Any], size: int, at_ms: float) -> Dict[str, Any]:
    # Console events are counted, never kept: they carry whatever the client logs.
    method, params = msg["method"], msg.get("params") or {}
    event = {"method": method, "bytes": size, "atMs": at_ms}
    if method.startswith("Runtime.executionContext"):
        event["params"] = without_function_text(params)
    elif method == "Runtime.bindingCalled":
        event.update(name=params.get("name"), payloadChars=len(params.get("payload") or ""))
    return event


def run_batch(batch_path: str, run_dir: str, level: str, host: str, port: int,
              title: str = SHARED_CONTEXT, boot_read: bool = False, out: Callable[[str], None] = print) -> int:
    """Run one batch. Returns 0 when every read ran, 1 when the batch ended early, 2 when refused."""
    folder = RunFolder(run_dir)
    batch = f"{os.path.splitext(os.path.basename(batch_path))[0]}@{utc_now()}"
    try:
        try:
            with open(batch_path, encoding="utf-8") as f:
                reads = plan(json.load(f), level)
        except (OSError, ValueError) as e:
            raise Refused(f"cannot read the batch {batch_path}: {e}") from None
        address = loopback_address(host, port)
        check_no_hub()
        with SessionLock(port):
            endpoint = Endpoint(address, port, folder, batch)
            if boot_read:
                targets = endpoint.get("/json/list")
            else:
                targets = wait_until_settled(lambda: endpoint.get("/json/list"))
            target = shared_context(targets, title)
            session = GuardedSession(address, port, target, level, folder, batch)
            return _run_reads(session, endpoint, reads, folder, batch, out)
    except Refused as e:
        folder.result(batch=batch, end="refused", reason=str(e))
        out(f"refused: {e}")
        return 2
    except Ended as e:
        folder.result(batch=batch, end=e.outcome, reason=e.detail)
        out(f"ended: {e}")
        return 1
    except KeyboardInterrupt:
        folder.result(batch=batch, end="interrupted")
        out("interrupted")
        return 130


def _resolved(read: Read, kept: Dict[str, str]) -> Dict[str, Any]:
    if read.kind not in ("function", "properties"):
        return read.params
    params = dict(read.params, objectId=kept[read.on])
    if read.refs:
        params["arguments"] = [{"objectId": kept[r]} for r in read.refs] + params["arguments"][len(read.refs):]
    return params


def _run_reads(session: GuardedSession, endpoint: Endpoint, reads: List[Read], folder: RunFolder,
               batch: str, out: Callable[[str], None]) -> int:
    current, slow, missing = None, 0, None
    try:
        session.open()
        for read in reads:
            current = read.name
            if read.pause_ms:
                time.sleep(read.pause_ms / 1000)
            events: List[Dict[str, Any]] = []
            cost = kept_cost = round_trip = None
            if read.kind == "http":
                value = endpoint.get(read.method.split(" ", 1)[1])
            else:
                params = _resolved(read, session.kept)
                sent = time.monotonic()
                reply, events = session.send(read.method, params, read=read.name)
                measured = _value(reply)
                if read.kind == "method":
                    value = reply.get("result")
                elif read.kind == "properties":
                    # Nothing runs in the client to time a listing; the round trip bounds its cost.
                    round_trip = _ms(sent)
                    listing = reply.get("result") or {}
                    value = property_summary(listing, read.names)
                    if read.keep:
                        found = _picked(listing, *read.keep)
                        if found:
                            session.kept[read.name] = found["objectId"]
                            value["kept"] = _kind({"value": found})
                        else:
                            missing = (read.name, f"{read.keep[0]} {read.keep[1]} has no object to keep")
                            value["missing"] = f"{read.keep[0]} {read.keep[1]}"
                elif params.get("objectGroup"):
                    value = {"kept": reply["result"]["result"].get("className")}
                else:
                    value, cost, kept_cost = measured.get("value"), measured.get("costMs"), measured.get("keptCostMs")
            flagged = any(isinstance(c, (int, float)) and c > SLOW_MS for c in (cost, kept_cost, round_trip))
            slow += flagged
            record = {"batch": batch, "read": read.name, "outcome": "ok", "value": value}
            if cost is not None:
                record.update(costMs=round(cost, 3), slow=flagged)
            if kept_cost is not None:
                record["keptCostMs"] = round(kept_cost, 3)
            if round_trip is not None:
                record.update(roundTripMs=round_trip, slow=flagged)
            if events:
                record["events"] = events
            folder.result(**record)
            if cost is not None:
                shown = f"{cost:8.2f} ms"
            elif round_trip is not None:
                shown = f"{round_trip:8.2f} rt"
            else:
                shown = " " * 11
            out(f"{'SLOW' if flagged else 'ok':5} {read.name:24} {shown}  {json.dumps(value, ensure_ascii=False)[:120]}")
            if missing:
                break
        if session.kept:
            current = "(release)"
            session.send("Runtime.releaseObjectGroup", {"objectGroup": OBJECT_GROUP}, read="(release)")
    except Ended as e:
        folder.result(batch=batch, read=current, outcome=e.outcome, error=e.detail)
        folder.result(batch=batch, end=e.outcome, reason=e.detail)
        out(f"ended at {current!r}: {e}")
        return 1
    finally:
        session.close()
    if missing:
        folder.result(batch=batch, end="missing", reason=missing[1])
        out(f"ended at {missing[0]!r}: missing: {missing[1]}")
        return 1
    folder.result(batch=batch, end="ok", reads=len(reads), slow=slow)
    out(f"batch {batch}: {len(reads)} reads, {slow} over {SLOW_MS:.0f} ms")
    return 0
