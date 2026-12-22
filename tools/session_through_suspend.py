"""Keeps one CDP session open through a suspend and logs every message with UTC times.

Runs on the device itself, because a tunnel drops with the suspend:

    printf '%s\n' "$PASSWORD" | systemd-run --user --scope python3 -I session_through_suspend.py 60 /tmp/deckprobe-run

The sudo password comes on standard input and stays in memory; the process detaches at once, so
it must start in a unit of its own on a system whose logind kills the session's processes. The
RTC alarm wakes the device after <seconds> and the suspend itself goes through logind; to use the
power button instead, pass 0 and press it. The folder gets audit.jsonl (each message sent and each
event received, console events by size only), results.jsonl and `done`. `lib/cdp.py` must be
importable: run from the checkout, or copy it as `cdp.py` beside this file.
"""
import datetime
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))
try:
    from lib import cdp
except ImportError:
    sys.path.insert(0, _HERE)
    import cdp

SECONDS, FOLDER = int(sys.argv[1]), sys.argv[2]
PASSWORD = sys.stdin.readline().rstrip("\n")
HOST, PORT, TITLE = "127.0.0.1", 8080, "SharedJSContext"

if os.fork():
    sys.exit(0)
os.setsid()
if os.fork():
    sys.exit(0)
os.makedirs(FOLDER, exist_ok=True)
log = open(os.path.join(FOLDER, "worker.log"), "a")
os.dup2(log.fileno(), 1)
os.dup2(log.fileno(), 2)
devnull = open(os.devnull)
os.dup2(devnull.fileno(), 0)
audit = open(os.path.join(FOLDER, "audit.jsonl"), "a")
results = open(os.path.join(FOLDER, "results.jsonl"), "a")


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def note(kind, **kw):
    audit.write(json.dumps({"ts": utc(), "kind": kind, **kw}, ensure_ascii=False) + "\n")
    audit.flush()


def result(**kw):
    results.write(json.dumps({"ts": utc(), **kw}, ensure_ascii=False) + "\n")
    results.flush()


def listing():
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/json/list", timeout=2) as resp:
            return json.load(resp)
    except Exception:
        return None


def settled(max_s=180):
    prev = since = None
    t0 = time.monotonic()
    while time.monotonic() - t0 < max_s:
        targets = listing()
        now = time.monotonic()
        sig = None if targets is None else tuple(sorted((t.get("type"), t.get("title"), t.get("id")) for t in targets))
        if sig is not None and sig == prev:
            since = now if since is None else since
            shared = [t for t in targets if t.get("title") == TITLE]
            if now - since >= 10 and len(shared) == 1:
                return shared[0]
        else:
            since = None
        prev = sig
        time.sleep(1)
    return None


KEPT_EVENTS = ("Runtime.executionContextDestroyed", "Runtime.executionContextsCleared",
               "Inspector.detached", "Inspector.targetCrashed", "Inspector.targetReloadedAfterCrash")


def kept_params(msg):
    params = msg.get("params") or {}
    if msg.get("method") == "Runtime.executionContextCreated":
        c = params.get("context", {})
        return {**{k: c.get(k) for k in ("id", "uniqueId", "name", "origin")}, "auxData": c.get("auxData")}
    return params if msg.get("method") in KEPT_EVENTS else {}


class Sess:
    def __init__(self, target):
        self.target = target
        self.sock = cdp._ws_handshake(HOST, PORT, cdp._ws_path(target, PORT))
        self.next = 1
        note("ws-open", targetId=target.get("id", "")[:8])

    def send(self, method, params=None):
        mid, self.next = self.next, self.next + 1
        msg = {"id": mid, "method": method}
        if params:
            msg["params"] = params
        cdp._ws_send(self.sock, json.dumps(msg))
        note("sent", id=mid, method=method, params=params or {})
        return mid

    def pump(self, until_id=None, timeout=5.0):
        """Reads until the reply to until_id, or until timeout; events are logged, large ones by size."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            raw = self._receive(deadline)
            if raw is None:
                break
            msg = json.loads(raw)
            if "id" not in msg:
                note("event", method=msg.get("method"), bytes=len(raw), params=kept_params(msg))
                continue
            note("reply", id=msg["id"], bytes=len(raw), error=msg.get("error"))
            if msg["id"] == until_id:
                return msg
        return None

    def _receive(self, deadline):
        self.sock.settimeout(max(0.1, deadline - time.monotonic()))
        try:
            return cdp.recv_message(self.sock, 4 << 20)
        except (socket.timeout, TimeoutError):
            return None

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass
        note("ws-close")


def evaluate(s):
    params = {"expression": "1+1", "returnByValue": True, "silent": True, "timeout": 1000}
    return s.pump(s.send("Runtime.evaluate", params), 5)


def sudo(*args):
    p = subprocess.run(["sudo", "-S", "-p", "", *args], input=PASSWORD + "\n", capture_output=True, text=True)
    return p.returncode, p.stdout.strip()[-200:], p.stderr.strip()[-200:]


def shell(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()[-400:]


STEAM_RUNTIME_DIR = (
    "pid=$(pgrep -u $(id -un) -x steam | head -n1); "
    "[ -n \"$pid\" ] && tr '\\0' '\\n' < /proc/$pid/environ | grep '^XDG_RUNTIME_DIR='"
)


def failure(e, size=200):
    return f"{type(e).__name__}: {str(e)[:size]}"


def opened(s, target):
    enabled = s.pump(s.send("Runtime.enable"), 5)
    inspector = s.pump(s.send("Inspector.enable"), 5)
    before = evaluate(s)
    result(phase="before", targetId=target["id"][:8], runtimeEnabled=enabled is not None,
           inspectorEnabled=inspector is not None, evaluate=(before or {}).get("result"))


def suspend():
    if SECONDS <= 0:
        result(phase="waiting", note="suspend and resume by the power button")
        return
    rc, out, err = sudo("rtcwake", "-m", "no", "-s", str(SECONDS))
    result(phase="rtc-alarm", rc=rc, out=out, err=err)
    rc, out, err = sudo("systemctl", "suspend")
    result(phase="suspend-command", rc=rc, err=err)


def resume_time(wall0, mono0):
    """UTC time once the wall clock runs 20 s ahead of the monotonic one, which only a suspend explains."""
    for _ in range(SECONDS + 900):
        time.sleep(1)
        if (time.time() - wall0) - (time.monotonic() - mono0) > 20:
            return utc()
    return None


def drained(s):
    try:
        s.pump(None, 3)
    except Exception as e:
        return failure(e)
    return None


def still_open(s):
    drain_error = drained(s)
    try:
        after = evaluate(s)
        alive = after is not None and "error" not in after
        result(phase="after", connectionOpen=alive, drain=drain_error, evaluate=(after or {}).get("result"))
        return alive
    except Exception as e:
        result(phase="after", connectionOpen=False, drain=drain_error, error=failure(e))
        return False


def reconnect(target):
    t2 = settled()
    if not t2:
        result(phase="reconnect", reason="no settled list after the resume")
        return
    time.sleep(10)
    s2 = Sess(t2)
    s2.pump(s2.send("Runtime.enable"), 5)
    s2.pump(s2.send("Runtime.disable"), 5)
    s2.close()
    result(phase="reconnect", sameTargetId=t2["id"] == target["id"], targetId=t2["id"][:8])


def main():
    result(phase="start", seconds=SECONDS, uptime=shell("cut -d' ' -f1 /proc/uptime"))
    target = settled()
    if not target:
        result(phase="abort", reason="no settled list")
        return
    s = Sess(target)
    opened(s, target)
    wall0, mono0 = time.time(), time.monotonic()
    suspend()
    resumed = resume_time(wall0, mono0)
    result(phase="resumed", at=resumed, wallSeconds=round(time.time() - wall0, 1),
           monotonicSeconds=round(time.monotonic() - mono0, 1), uptime=shell("cut -d' ' -f1 /proc/uptime"))
    time.sleep(10)
    alive = still_open(s)
    s.close()
    if not alive:
        reconnect(target)
    result(phase="xdg-after-suspend",
           userManager=shell("systemctl --user show-environment | grep '^XDG_RUNTIME_DIR='"),
           steamProcess=shell(STEAM_RUNTIME_DIR),
           runDir=shell("stat -c '%n %a %U:%G' /run/user/$(id -u); findmnt -no FSTYPE /run/user/$(id -u)"))
    result(phase="done")

try:
    main()
except Exception as e:
    result(phase="crash", error=f"{type(e).__name__}: {str(e)[:300]}")
finally:
    open(os.path.join(FOLDER, "done"), "w").close()
