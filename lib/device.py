"""The device over SSH: commands, root scripts, copies and the tunnel to its debugger.

The device is `DECK_USER@DECK_HOST` unless a destination is given. The sudo password travels only
on sudo's standard input, and the host name is left out of what errors print.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List, Optional

from . import config

SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]


def destination(given: str = "") -> str:
    user, host = os.environ.get("DECK_USER", ""), os.environ.get("DECK_HOST", "")
    found = given or (f"{user}@{host}" if user and host else host)
    if not found:
        raise SystemExit("no device: pass --ssh USER@HOST or set DECK_USER and DECK_HOST")
    return found


def hide_host(text: str, where: str) -> str:
    host = where.rpartition("@")[2]
    return text.replace(host, "<device>") if host else text


def ssh_command(where: str, command: str, sudo: bool = False) -> List[str]:
    remote = f"sudo -S -p '' bash -c {shlex.quote(command)}" if sudo else command
    return ["ssh", *SSH_OPTIONS, where, remote]


def run(command: str, where: str = "", sudo: bool = False, stdin: str = "",
        timeout: Optional[float] = None) -> subprocess.CompletedProcess:
    """Runs `command` on the device; with `sudo`, as root, the password first on its input."""
    where = destination(where)
    feed = f"{config.sudo_password()}\n{stdin}" if sudo else stdin
    done = subprocess.run(ssh_command(where, command, sudo), input=feed, capture_output=True, text=True,
                          timeout=timeout)
    done.stderr = hide_host(done.stderr, where)
    return done


def checked(command: str, where: str = "", sudo: bool = False, stdin: str = "") -> str:
    """The command's output; a failure raises with what it printed on standard error."""
    done = run(command, where, sudo, stdin)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or f"exit code {done.returncode} on the device")
    return done.stdout


def script_line(*args: str) -> str:
    """The device's command line for a Python file read from standard input, each argument quoted."""
    return " ".join(["python3", "-I", "-", *map(shlex.quote, args)])


def script(path: Path, *args: str, where: str = "") -> str:
    """Runs a Python file of DeckProbe's on the device, from standard input; nothing is copied there."""
    return checked(script_line(*args), where, stdin=path.read_text(encoding="utf-8"))


def copy(local: Path, remote: str, where: str = "", back: bool = False) -> None:
    """Copies a file to the device, or from it with `back`."""
    where = destination(where)
    pair = [f"{where}:{remote}", str(local)] if back else [str(local), f"{where}:{remote}"]
    done = subprocess.run(["scp", "-q", *SSH_OPTIONS, *pair], capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(hide_host(done.stderr.strip(), where) or "the copy failed")


def control_socket(local_port: int) -> str:
    folder = config.output_dir("tunnel")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return str(folder / f"{local_port}.sock")


def tunnel_command(action: str, where: str, local_port: int, remote_port: int) -> list:
    """The ssh command line: one forward from loopback here to loopback on the device."""
    base = ["ssh", "-S", control_socket(local_port), "-o", "BatchMode=yes"]
    if action == "open":
        forward = f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}"
        return [*base, "-M", "-f", "-N", "-o", "ExitOnForwardFailure=yes", "-L", forward, where]
    return [*base, "-O", "exit" if action == "close" else "check", where]


def tunnel(action: str, where: str, local_port: int, remote_port: int = 8080) -> int:
    # The ssh left in the background keeps whatever output it was given, so it gets a file, never
    # a pipe a caller might be reading to its end.
    command = tunnel_command(action, where, local_port, remote_port)
    with tempfile.TemporaryFile("w+") as errors:
        code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors).returncode
        errors.seek(0)
        said = hide_host(errors.read().strip(), where)
    if code and action == "open" and said:
        print(said, file=sys.stderr)
    return code


@contextmanager
def tunnel_during(local_port: int, remote_port: int = 8080, where: str = "") -> Iterator[bool]:
    """The tunnel open while the block runs. One that was already open stays open; one opened
    here is closed at the end, also on error. Gives whether it was opened here."""
    where = destination(where)
    if tunnel("status", where, local_port, remote_port) == 0:
        yield False
        return
    if tunnel("open", where, local_port, remote_port):
        raise RuntimeError(f"the tunnel to the device did not open on port {local_port}")
    try:
        yield True
    finally:
        tunnel("close", where, local_port, remote_port)


@contextmanager
def maybe_tunnel(wanted: bool, local_port: int) -> Iterator[None]:
    if not wanted:
        yield
        return
    with tunnel_during(local_port):
        yield
