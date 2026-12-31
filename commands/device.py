"""`device`: the connection to a client and the device it runs on. Targets, the SSH tunnel, the
session lock, commands and the state of the device, a client restart, plugin installs, free space,
and putting the client back as it was."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import emit

FLAG_FILE = "~/.steam/steam/.cef-enable-remote-debugging"
REMOTE = Path(__file__).resolve().parent.parent / "lib" / "remote"


def add(sub) -> None:
    group = sub.add_parser("device", help="targets, SSH tunnel, state, plugins, client restart, free space, restore",
                           description="The connection to a client and the device it runs on.")
    commands = group.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True
    commands.add_parser("targets", help="list the debugger's targets with their aliases").set_defaults(func=targets)
    _tunnel(commands.add_parser("tunnel", help="open, close or check the SSH tunnel to a device's debugger"))
    _lock(commands.add_parser("lock", help="show the session lock, or hold it while a command runs"))
    _ssh(commands.add_parser("ssh", help="run a shell command on the device, as root with --sudo"))
    _state(commands.add_parser("state", help="the device's builds, running game, free space and plugins, read only"))
    _restart(commands.add_parser("restart-client", help="restart the client and return once its targets have settled"))
    _plugin(commands.add_parser("plugin", help="install a plugin's ZIP with its host stopped, or put back the earlier"))
    _limits(commands.add_parser("limits", help="fail when /dev/shm or /tmp on the device is too full"))
    _restore(commands.add_parser("restore", help="close the tunnel and remove what DeckProbe left in the client"))


def _ssh_option(p) -> None:
    p.add_argument("--ssh", default="", metavar="USER@HOST", help="the device (default DECK_USER@DECK_HOST)")


def _local_port(given: int) -> int:
    return given or int(os.environ.get("DECK_CDP_PORT") or 18080)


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


def tunnel(args) -> int:
    from ..lib import device

    local = _local_port(args.local_port)
    code = device.tunnel(args.action, device.destination(args.ssh), local, args.remote_port)
    if args.action == "open" and code == 0:
        print(f"tunnel open: 127.0.0.1:{local} -> device 127.0.0.1:{args.remote_port}; "
              "close it with `device tunnel close`")
    elif args.action == "status":
        print("tunnel open" if code == 0 else "tunnel closed")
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


def _ssh(p) -> None:
    _ssh_option(p)
    p.add_argument("--sudo", action="store_true", help="as root; DECK_SUDO_PASS goes only to sudo's standard input")
    p.add_argument("--stdin", action="store_true", help="pass this standard input on, such as a script for `bash -s`")
    p.add_argument("command", nargs=argparse.REMAINDER, help="the command line, run by the device's shell")
    p.set_defaults(func=ssh)


def ssh(args) -> int:
    from ..lib import device

    if args.sudo and args.stdin:
        print("error: --sudo keeps standard input for the password; send a script without --sudo", file=sys.stderr)
        return 2
    stdin = sys.stdin.read() if args.stdin else ""
    done = device.run(" ".join(args.command), args.ssh, sudo=args.sudo, stdin=stdin)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def _host_options(p) -> None:
    p.add_argument("--plugins-dir", default=os.environ.get("DECKPROBE_PLUGINS_DIR", ""),
                   help="the folder the plugin host loads plugins from (default DECKPROBE_PLUGINS_DIR)")
    p.add_argument("--service", default=os.environ.get("DECKPROBE_PLUGIN_SERVICE", ""),
                   help="the plugin host's system service (default DECKPROBE_PLUGIN_SERVICE)")


def _state(p) -> None:
    _ssh_option(p)
    _host_options(p)
    p.add_argument("--plugin", action="append", default=[], metavar="FOLDER",
                   help="a plugin folder to report: version and one SHA-256 over its files (repeatable)")
    p.add_argument("--process", action="append", default=[], metavar="NAME", help="count processes by name")
    p.add_argument("--count", action="append", default=[], metavar="GLOB", help="count paths matching (repeatable)")
    p.set_defaults(func=state)


def state_args(args) -> list:
    pairs = [("--plugins-dir", args.plugins_dir), ("--service", args.service)]
    pairs += [(flag, v) for flag, values in (("--plugin", args.plugin), ("--process", args.process),
                                             ("--count", args.count)) for v in values]
    return [part for flag, value in pairs if value for part in (flag, value)]


def state(args) -> int:
    import json

    from ..lib import device

    return emit(lambda: json.loads(device.script(REMOTE / "state.py", *state_args(args), where=args.ssh)))


def _restart(p) -> None:
    _ssh_option(p)
    p.add_argument("--unit", default="steam-launcher.service", help="the client's user unit (default %(default)s)")
    p.add_argument("--force", action="store_true",
                   help="restart it even when its unit became active less than a minute ago")
    p.set_defaults(func=restart_client)


def restart_args(args) -> list:
    return ["--unit", args.unit, *(["--force"] if args.force else [])]


def restart_client(args) -> int:
    from ..lib import device

    done = device.run(device.script_line(*restart_args(args)), args.ssh,
                      stdin=(REMOTE / "restart_client.py").read_text(encoding="utf-8"))
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def _plugin(p) -> None:
    p.add_argument("action", choices=["install", "restore"])
    p.add_argument("source", help="the plugin's ZIP to install, or the plugin folder name to restore")
    _ssh_option(p)
    _host_options(p)
    p.add_argument("--root-owned", default=os.environ.get("DECKPROBE_PLUGIN_ROOT_OWNED", ""),
                   help="comma-separated paths in the plugin folder that root owns, `.` for the folder itself")
    p.add_argument("--host-global", default=os.environ.get("DECKPROBE_PLUGIN_HOST_GLOBAL", ""),
                   help="a global the host sets in the SharedJSContext once it has loaded")
    p.add_argument("--host-resource", default=os.environ.get("DECKPROBE_PLUGIN_HOST_RESOURCE", ""),
                   help="the start of the address the host serves its files from")
    p.add_argument("--timeout-s", type=float, default=90, help="how long the host may take to load again")
    p.add_argument("--kept", choices=["replace", "reuse"], default="",
                   help="install, with a folder already kept for the plugin: replace it with the one installed now,"
                        " or reuse it for restore")
    p.add_argument("--tunnel", action="store_true", help="open the tunnel for the check when it is closed")
    p.set_defaults(func=plugin)


def plugin(args) -> int:
    from ..lib import device, plugin as plugins

    if not (args.service and args.plugins_dir):
        print("error: name the host: --service and --plugins-dir, or their DECKPROBE_* settings", file=sys.stderr)
        return 2
    host = plugins.Host(args.service, args.plugins_dir, [r.strip() for r in args.root_owned.split(",") if r.strip()],
                        args.host_global, args.host_resource)

    def produce():
        with device.maybe_tunnel(args.tunnel, _local_port(0)):
            if args.action == "install":
                return plugins.install(Path(args.source), host, args.ssh, args.timeout_s, args.kept)
            return plugins.restore(args.source, host, args.ssh, args.timeout_s)

    return emit(produce)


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
    from ..lib import device

    command = "df -P /dev/shm /tmp"
    if args.here:
        done = subprocess.run(command.split(), capture_output=True, text=True)
    else:
        done = device.run(command, args.ssh)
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
    from ..lib import device, run

    for target in ("sjc", "bp", "qam"):
        emit(lambda: {target: run.run("explore/scratch", target=target, args={"remove": True})})
    local = _local_port(args.local_port)
    if os.path.exists(device.control_socket(local)):
        device.tunnel("close", device.destination(args.ssh), local)
    if args.remove_flag:
        return remove_flag(device.destination(args.ssh))
    print("the debugger port stays open until the client restarts without its flag file; see --remove-flag")
    return 0


def remove_flag(destination: str) -> int:
    answer = input(f"remove {FLAG_FILE} on {destination}? The port closes at the client's next start. [y/N] ")
    if answer.strip().lower() != "y":
        return 1
    return subprocess.run(["ssh", "-o", "BatchMode=yes", destination, f"rm -f {FLAG_FILE}"]).returncode
