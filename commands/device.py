"""`device`: the connection to a client. Targets, the SSH tunnel, the session lock, the device's
free space, and putting the client back as it was."""
import os
import subprocess
import sys

from . import emit

FLAG_FILE = "~/.steam/steam/.cef-enable-remote-debugging"


def add(sub) -> None:
    group = sub.add_parser("device", help="targets, SSH tunnel, session lock, free space, restore",
                           description="The connection to a client.")
    commands = group.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True
    commands.add_parser("targets", help="list the debugger's targets with their aliases").set_defaults(func=targets)
    _tunnel(commands.add_parser("tunnel", help="open, close or check the SSH tunnel to a device's debugger"))
    _lock(commands.add_parser("lock", help="show the session lock, or hold it while a command runs"))
    _limits(commands.add_parser("limits", help="fail when /dev/shm or /tmp on the device is too full"))
    _restore(commands.add_parser("restore", help="close the tunnel and remove what DeckProbe left in the client"))


def ssh_destination(given: str = "") -> str:
    user, host = os.environ.get("DECK_USER", ""), os.environ.get("DECK_HOST", "")
    destination = given or (f"{user}@{host}" if user and host else host)
    if not destination:
        raise SystemExit("no device: pass --ssh USER@HOST or set DECK_USER and DECK_HOST")
    return destination


def _ssh_option(p) -> None:
    p.add_argument("--ssh", default="", metavar="USER@HOST", help="the device (default DECK_USER@DECK_HOST)")


def targets(args) -> int:
    from ..lib import config
    from ..lib.cdp import ALIASES, list_targets

    def produce():
        found = list_targets(*config.endpoint())
        alias = lambda t: next((a for a, match in ALIASES.items() if match(t)), None)  # noqa: E731
        return [{"alias": alias(t), "id": t.get("id"), "title": t.get("title", "")} for t in found]

    return emit(produce)


def _tunnel(p) -> None:
    p.add_argument("action", choices=["open", "close", "status"])
    _ssh_option(p)
    p.add_argument("--local-port", type=int, default=0, help="port on this machine (default DECK_CDP_PORT or 18080)")
    p.add_argument("--remote-port", type=int, default=8080, help="debugger port on the device (default 8080)")
    p.set_defaults(func=tunnel)


def control_socket(local_port: int) -> str:
    from ..lib import config

    folder = config.output_dir("tunnel")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return str(folder / f"{local_port}.sock")


def tunnel_command(action: str, destination: str, local_port: int, remote_port: int) -> list:
    """The ssh command line: one forward from loopback here to loopback on the device."""
    base = ["ssh", "-S", control_socket(local_port), "-o", "BatchMode=yes"]
    if action == "open":
        forward = f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}"
        return [*base, "-M", "-f", "-N", "-o", "ExitOnForwardFailure=yes", "-L", forward, destination]
    return [*base, "-O", "exit" if action == "close" else "check", destination]


def tunnel(args) -> int:
    local = args.local_port or int(os.environ.get("DECK_CDP_PORT") or 18080)
    command = tunnel_command(args.action, ssh_destination(args.ssh), local, args.remote_port)
    code = subprocess.run(command).returncode
    if args.action == "open" and code == 0:
        print(f"tunnel open: 127.0.0.1:{local} -> device 127.0.0.1:{args.remote_port}; "
              "close it with `device tunnel close`")
    return code


def _lock(p) -> None:
    p.add_argument("command", nargs="*", help="a command to run while the lock is held")
    p.add_argument("--port", type=int, default=0, help="the port the lock is for (default the debugger's)")
    p.set_defaults(func=lock)


def lock(args) -> int:
    from ..lib import config
    from ..lib.guard import Refused, SessionLock

    held = SessionLock(args.port or config.endpoint()[1])
    try:
        with held:
            if not args.command:
                print(f"free: {held.path}")
                return 0
            return subprocess.run(args.command).returncode
    except Refused as e:
        print(f"held: {e}", file=sys.stderr)
        return 1


def _limits(p) -> None:
    _ssh_option(p)
    p.add_argument("--max-percent", type=int, default=50, help="highest use accepted (default 50)")
    p.add_argument("--here", action="store_true", help="check this machine instead of the device")
    p.set_defaults(func=limits)


def usage(df_output: str) -> dict:
    """Use in percent per mount point, from `df -P`."""
    rows = [line.split() for line in df_output.strip().splitlines()[1:]]
    return {row[-1]: int(row[-2].rstrip("%")) for row in rows if len(row) >= 6}


def limits(args) -> int:
    command = ["df", "-P", "/dev/shm", "/tmp"]
    if not args.here:
        command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", ssh_destination(args.ssh), *command]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode:
        print(done.stderr.strip(), file=sys.stderr)
        return 2
    found = usage(done.stdout)
    print("\n".join(f"{mount}: {used}%" for mount, used in found.items()))
    return 1 if any(used >= args.max_percent for used in found.values()) else 0


def _restore(p) -> None:
    _ssh_option(p)
    p.add_argument("--local-port", type=int, default=0, help="the tunnel's port (default DECK_CDP_PORT or 18080)")
    p.add_argument("--remove-flag", action="store_true",
                   help="also remove the file that turns the debugger port on, after a confirmation")
    p.set_defaults(func=restore)


def restore(args) -> int:
    from ..lib import run

    for target in ("sjc", "bp", "qam"):
        emit(lambda: {target: run.run("explore/scratch", target=target, args={"remove": True})})
    local = args.local_port or int(os.environ.get("DECK_CDP_PORT") or 18080)
    if os.path.exists(control_socket(local)):
        subprocess.run(tunnel_command("close", ssh_destination(args.ssh), local, 8080))
    if args.remove_flag:
        return remove_flag(ssh_destination(args.ssh))
    print("the debugger port stays open until the client restarts without its flag file; see --remove-flag")
    return 0


def remove_flag(destination: str) -> int:
    answer = input(f"remove {FLAG_FILE} on {destination}? The port closes at the client's next start. [y/N] ")
    if answer.strip().lower() != "y":
        return 1
    return subprocess.run(["ssh", "-o", "BatchMode=yes", destination, f"rm -f {FLAG_FILE}"]).returncode
