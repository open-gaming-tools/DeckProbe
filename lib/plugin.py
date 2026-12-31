"""Installing a plugin from its ZIP on a device whose plugin host runs as a system service, and
putting back what was there.

The host's service is stopped while the plugin folder changes and started again afterwards. The
first install keeps the folder it replaces in `~/.cache/deckprobe/kept/<name>` on the device, and
`restore` puts that one back, so any number of installs in between end as the device was. Each
reports whether the host has loaded again, as the client's SharedJSContext shows it: a new
context, or, in the same one, the host's global appearing or a fetch from the host starting after
the service came back.
"""
from __future__ import annotations

import hashlib
import shlex
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import device, run

KEPT = ".cache/deckprobe/kept"
INBOX = "/tmp/deckprobe-plugin"
CGROUPS = "/sys/fs/cgroup"
# Compared by content: files from a ZIP all carry its old dates, so a rebuilt file can have the size
# and time of the one it replaces, which rsync would otherwise take as unchanged.
MIRROR = "rsync -a --checksum --delete"


@dataclass
class Host:
    service: str
    plugins_dir: str
    root_owned: List[str] = field(default_factory=list)
    global_name: str = ""
    resource: str = ""


def folder_name(zip_path: Path) -> str:
    """The ZIP's one top folder, which is the plugin's folder on the device."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.strip("/")]
    tops = {n.split("/", 1)[0] for n in names}
    if len(tops) != 1 or not all("/" in n for n in names):
        raise ValueError(f"{zip_path.name} must hold exactly one folder at its top")
    return tops.pop()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _owners(host: Host, target: str) -> List[str]:
    lines = [f'chown -R "$SUDO_USER": {target}']
    for rel in host.root_owned:
        lines.append(f"chown root:root {target}/{shlex.quote(rel)}" if rel != "." else f"chown root:root {target}")
    return lines


def _stop(service: str) -> List[str]:
    """Stops the service and ends what it leaves running in its control group: a service that kills
    only its main process (`KillMode=process`) keeps the rest alive, and the next start adds another
    instance beside it. When some process outlives SIGKILL, the service stays stopped."""
    return [
        f"group=$(systemctl show -p ControlGroup --value {service})",
        # Only the service's own group: an empty answer must never become the root group.
        'case "$group" in /*.service) ;; *) group= ;; esac',
        f'left() {{ [ -n "$group" ] || return 0; for pid in $(cat "{CGROUPS}$group/cgroup.procs" 2>/dev/null); do'
        ' kill -0 "$pid" 2>/dev/null && echo "$pid"; done; true; }',
        f"systemctl stop {service}",
        "for signal in TERM KILL; do",
        '  pids=$(left); [ -n "$pids" ] || break',
        '  kill -s "$signal" $pids 2>/dev/null || true',
        '  for _ in 1 2 3 4 5; do [ -n "$(left)" ] || break; sleep 1; done',
        "done",
        'pids=$(left); [ -z "$pids" ] || { echo "still running after the stop:" $pids >&2; exit 4; }',
    ]


def _around(host: Host, body: List[str]) -> str:
    """`body` as root with the service stopped; the service starts again also when `body` fails."""
    service = shlex.quote(host.service)
    return "\n".join(["set -e", *_stop(service), f"trap 'systemctl start {service}' EXIT", *body,
                      "trap - EXIT", f"systemctl start {service}", f"systemctl is-active {service}"])


def _mirror(source: str, target: str) -> List[str]:
    """Copies `source` over `target` and fails unless every file now matches it byte for byte."""
    return [f"{MIRROR} {source}/ {target}/",
            f"diff -rq {source} {target} >/dev/null || {{ echo 'the plugin folder does not match' >&2; exit 5; }}"]


def _target(host: Host, name: str) -> str:
    return shlex.quote(f"{host.plugins_dir.rstrip('/')}/{name}")


def install_script(host: Host, name: str, kept: str) -> str:
    target, kept = _target(host, name), shlex.quote(kept)
    return _around(host, [
        f"if [ -d {target} ] && [ ! -d {kept} ]; then cp -a {target} {kept}; fi",
        f"mkdir -p {target}",
        *_mirror(f"{INBOX}/unpacked/{shlex.quote(name)}", target),
        *_owners(host, target),
        f"rm -rf {INBOX}",
    ])


def restore_script(host: Host, name: str, kept: str) -> str:
    target, kept = _target(host, name), shlex.quote(kept)
    missing = f"[ -d {kept} ] || {{ echo 'nothing kept for this plugin' >&2; exit 3; }}"
    return missing + "\n" + _around(host, [
        *_mirror(kept, target),
        f"rm -rf {kept}",
        f'rmdir --ignore-fail-on-non-empty "$(dirname {kept})" "$(dirname "$(dirname {kept})")"',
    ])


def kept_folder(name: str, where: str, create: bool = False) -> str:
    """Where the device keeps the folder an install replaced, in the SSH user's home; the folder
    above it is made as that user, so nothing of root's is left there."""
    making = f'mkdir -p "$HOME/{KEPT}" && ' if create else ""
    home = device.checked(f'{making}printf %s "$HOME"', where).strip()
    return f"{home}/{KEPT}/{name}"


def mark(host: Host) -> Optional[Dict[str, Any]]:
    """The shared context's mark, or None while it cannot be read."""
    try:
        return run.run("device/host-mark", target="sjc", args={"global": host.global_name, "resource": host.resource})
    except (OSError, RuntimeError, ValueError):
        return None


def _same_context(seen: Dict[str, Any], before: Dict[str, Any], host: Host) -> Optional[str]:
    if host.global_name and seen["global"] and not before["global"]:
        return "global appeared"
    return "host fetch" if host.resource and seen["latestFetch"] > before["now"] else None


def loaded(seen: Optional[Dict[str, Any]], before: Optional[Dict[str, Any]], host: Host) -> Optional[str]:
    """Why the host counts as loaded again, or None while it does not."""
    if not seen or (host.global_name and not seen["global"]):
        return None
    if before is None or seen["origin"] != before["origin"]:
        return "new context"
    return _same_context(seen, before, host)


def loaded_again(before: Optional[Dict[str, Any]], host: Host, timeout_s: float) -> Dict[str, Any]:
    started = time.monotonic()
    signal = loaded(mark(host), before, host)
    while signal is None and time.monotonic() - started < timeout_s:
        time.sleep(1)
        signal = loaded(mark(host), before, host)
    return {"loaded": signal is not None, "signal": signal, "afterS": round(time.monotonic() - started, 1)}


def refuse_with_a_game(where: str) -> None:
    if device.run("pgrep -f '[S]teamLaunch' >/dev/null", where).returncode == 0:
        raise RuntimeError("a game is running on the device; close it first")


def install(zip_path: Path, host: Host, where: str = "", timeout_s: float = 90) -> Dict[str, Any]:
    name = folder_name(zip_path)
    refuse_with_a_game(where)
    before = mark(host)
    device.checked(f"rm -rf {INBOX} && mkdir -p {INBOX}", where)
    device.copy(zip_path, f"{INBOX}/plugin.zip", where)
    device.checked(f"cd {INBOX} && unzip -q plugin.zip -d unpacked", where)
    script = install_script(host, name, kept_folder(name, where, create=True))
    active = device.checked(script, where, sudo=True).strip().rpartition("\n")[2]
    return {"plugin": name, "zipSha256": sha256(zip_path), "service": active,
            **loaded_again(before, host, timeout_s)}


def restore(name: str, host: Host, where: str = "", timeout_s: float = 90) -> Dict[str, Any]:
    refuse_with_a_game(where)
    before = mark(host)
    script = restore_script(host, name, kept_folder(name, where))
    active = device.checked(script, where, sudo=True).strip().rpartition("\n")[2]
    return {"plugin": name, "restored": True, "service": active, **loaded_again(before, host, timeout_s)}
