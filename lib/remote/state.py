"""The device's state, read only: the system and client builds, a running game, free space and,
when named, a plugin host's service, its plugins, processes and path counts. One JSON object.

    python3 -I - [--plugins-dir DIR] [--plugin NAME]... [--service UNIT] [--process NAME]...
                 [--count GLOB]... [--mount PATH]...
"""
import argparse
import glob
import hashlib
import json
import os
import re
import subprocess

OS_FIELDS = ("ID", "VARIANT_ID", "VERSION_ID", "BUILD_ID")
BUILD_ID = re.compile(rb"-buildid=(\d+)")


def os_release(path="/etc/os-release"):
    pairs = {}
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            key, _, value = line.strip().partition("=")
            pairs[key] = value.strip('"')
    return {k: pairs.get(k) for k in OS_FIELDS}


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def manifest_version(path):
    found = re.search(r'"version"\s+"([^"]+)"', read(path) or "")
    return found.group(1) if found else None


def client(steam):
    package = os.path.join(steam, "package")
    manifests = sorted(glob.glob(os.path.join(package, "steam_client_*.manifest")))
    return {"channel": read(os.path.join(package, "beta")) or "stable",
            "manifests": {os.path.basename(m): manifest_version(m) for m in manifests},
            "uiFiles": len(glob.glob(os.path.join(steam, "steamui", "*")))}


def command_lines(proc="/proc"):
    for cmdline in glob.glob(os.path.join(proc, "[0-9]*", "cmdline")):
        try:
            with open(cmdline, "rb") as f:
                yield f.read().replace(b"\0", b" ")
        except OSError:
            continue


def processes(names, proc="/proc"):
    lines = list(command_lines(proc))
    builds = sorted({m.group(1).decode() for line in lines for m in BUILD_ID.finditer(line)})
    game = sum(1 for line in lines if b"SteamLaunch" in line)
    named = {n: sum(1 for line in lines if os.path.basename(line.split(b" ")[0]).decode(errors="replace") == n)
             for n in names}
    return {"webhelperBuilds": builds, "gameRunning": game > 0, "running": named}


def used_percent(path):
    try:
        s = os.statvfs(path)
    except OSError:
        return None
    return round(100 * (s.f_blocks - s.f_bfree) / max(s.f_blocks, 1), 1)


def service(unit):
    if not unit:
        return None
    ask = lambda verb: subprocess.run(["systemctl", verb, unit], capture_output=True, text=True).stdout.strip()  # noqa: E731
    return {"unit": unit, "active": ask("is-active"), "enabled": ask("is-enabled")}


def tree_digest(folder):
    """One SHA-256 over every file's path and content, so two installs compare by one value."""
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            digest.update(os.path.relpath(path, folder).encode() + b"\0")
            with open(path, "rb") as f:
                digest.update(hashlib.sha256(f.read()).digest())
    return digest.hexdigest()


def plugin(folder):
    if not os.path.isdir(folder):
        return None
    try:
        version = json.loads(read(os.path.join(folder, "package.json")) or "{}").get("version")
    except ValueError:
        version = None
    return {"version": version, "sha256": tree_digest(folder)}


def plugins(folder, names):
    if not folder:
        return None
    entries = [e for e in os.listdir(folder) if os.path.isdir(os.path.join(folder, e))] if os.path.isdir(folder) else []
    return {"folders": len(entries), "named": {n: plugin(os.path.join(folder, n)) for n in names}}


def state(args):
    steam = os.path.expanduser(args.steam)
    return {"os": os_release(), "client": client(steam), **processes(args.process),
            "usedPercent": {m: used_percent(m) for m in args.mount or ["/dev/shm", "/tmp", "/home"]},
            "service": service(args.service),
            "plugins": plugins(args.plugins_dir and os.path.expanduser(args.plugins_dir), args.plugin),
            "counts": {g: len(glob.glob(os.path.expanduser(g))) for g in args.count}}


def parser():
    p = argparse.ArgumentParser(prog="state")
    p.add_argument("--steam", default="~/.local/share/Steam")
    p.add_argument("--plugins-dir", default="")
    p.add_argument("--service", default="")
    for many in ("--plugin", "--process", "--count", "--mount"):
        p.add_argument(many, action="append", default=[])
    return p


if __name__ == "__main__":
    print(json.dumps(state(parser().parse_args()), indent=1))
