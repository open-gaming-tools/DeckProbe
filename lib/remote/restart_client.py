"""Restarts the client from outside and returns once its debugger targets have settled: one
SharedJSContext, at least four targets and a list that no longer changes, within 150 s. Then it
removes this user's client segments in /dev/shm that no live process maps and that are older than
the restart. A unit that became active less than RECENT_S seconds ago is left alone unless --force
is given. One JSON object per line; exit code 0 when the client settled, 1 when it did not, 2 when
the restart was refused.

    python3 -I - [--unit steam-launcher.service] [--port 8080] [--force]
"""
import argparse
import glob
import json
import os
import re
import subprocess
import time
import urllib.request
from datetime import datetime, timezone

SHM = "/dev/shm"
QUIET_S, FIRST_S, CEILING_S, MIN_TARGETS = 12, 25, 150, 4
RECENT_S = 60


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def say(event, **fields):
    print(json.dumps({"ts": now(), "event": event, **fields}), flush=True)


def used_percent(path=SHM):
    s = os.statvfs(path)
    return round(100 * (s.f_blocks - s.f_bfree) / max(s.f_blocks, 1), 1)


def mapped_segments(pattern, proc="/proc"):
    found = set()
    for maps in glob.glob(os.path.join(proc, "[0-9]*", "maps")):
        try:
            with open(maps) as f:
                found.update(pattern.findall(f.read()))
        except OSError:
            continue
    return found


def orphans(folder, uid, older_than, mapped):
    """This user's client segments in `folder` that no process maps and that predate `older_than`."""
    for path in glob.glob(os.path.join(folder, f"u{uid}-Shm_*")):
        try:
            if os.path.basename(path) not in mapped and os.stat(path).st_mtime < older_than:
                yield path
        except OSError:
            continue


def remove_orphans(older_than, folder=SHM, proc="/proc"):
    uid = os.getuid()
    pattern = re.compile(r"/(u%d-Shm_[0-9a-f]+)" % uid)
    removed, freed = 0, 0
    for path in list(orphans(folder, uid, older_than, mapped_segments(pattern, proc))):
        size = os.stat(path).st_size
        os.unlink(path)
        removed, freed = removed + 1, freed + size
    return removed, round(freed / 1048576, 1)


def active_for(unit):
    """Seconds since `unit` last became active; None when it has not since boot."""
    shown = subprocess.run(["systemctl", "--user", "show", "--value", "-p", "ActiveEnterTimestampMonotonic", unit],
                           capture_output=True, text=True).stdout.strip()
    entered = int(shown) if shown.isdigit() else 0
    return time.monotonic() - entered / 1e6 if entered else None


def too_recent(age, force):
    return not force and age is not None and age < RECENT_S


def listing(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
            return sorted((t.get("type"), t.get("title")) for t in json.load(r)), None
    except (OSError, ValueError) as e:
        return None, type(e).__name__


def settled(targets, quiet, elapsed):
    shared = sum(1 for _, title in targets or [] if title == "SharedJSContext")
    return shared == 1 and len(targets) >= MIN_TARGETS and quiet >= QUIET_S and elapsed >= FIRST_S


def settle(port, started):
    last, since = "start", time.monotonic()
    while time.monotonic() - started <= CEILING_S:
        targets, error = listing(port)
        key = json.dumps(targets) if targets is not None else error
        if key != last:
            last, since = key, time.monotonic()
            say("changed", t=round(time.monotonic() - started, 1), targets=len(targets or []), error=error)
        if settled(targets, time.monotonic() - since, time.monotonic() - started):
            return True
        time.sleep(1)
    return False


def main(argv=None):
    p = argparse.ArgumentParser(prog="restart_client")
    p.add_argument("--unit", default="steam-launcher.service")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--force", action="store_true")
    args = p.parse_args(argv)
    age = active_for(args.unit)
    if too_recent(age, args.force):
        say("refused", activeForS=round(age, 1), recentS=RECENT_S)
        return 2
    say("before", shmUsedPercent=used_percent())
    requested, started = time.time(), time.monotonic()
    rc = subprocess.run(["systemctl", "--user", "restart", args.unit]).returncode
    say("restart returned", rc=rc)
    ok = settle(args.port, started)
    say("settled" if ok else "gave up", t=round(time.monotonic() - started, 1))
    removed, freed = remove_orphans(requested)
    say("shm cleanup", removed=removed, freedMB=freed, shmUsedPercent=used_percent(), settled=ok)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
