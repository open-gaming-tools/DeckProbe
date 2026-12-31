"""`explore`: read what the client holds. Everything here is a read, except `probe`'s `center`,
`center-follow` and `diff-focus` modes, which scroll or move focus, and `event`, which keeps a
callback registered until it is collected."""
import os
from pathlib import Path
import subprocess
import sys
import time

from . import emit

PROBE_MODES = ("smoke", "mount", "rows", "focus", "center", "center-follow", "diff-focus", "ancestors")


def add(sub) -> None:
    group = sub.add_parser("explore", help="read what the client holds: probes, members, stores, React, styles, scopes",
                           description="Read what the client holds.")
    commands = group.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True
    probe_parser(
        commands.add_parser("probe", help="the guarded probe on a reads file, or a quick check of a project's page")
    )
    diag_parser(commands.add_parser("diag", help="list or run a project's diagnostic scripts"))
    _members(commands.add_parser("members", help="the members of an object, by dotted path"))
    _store(commands.add_parser("store", help="the fields of an object or of one item of a list"))
    _react(commands.add_parser("react", help="the React components above an element"))
    _classes(commands.add_parser("classes", help="class names used in the stylesheets"))
    _elements(commands.add_parser("elements", help="box and computed styles of matching elements"))
    _event(commands.add_parser("event", help="the payload of a RegisterFor... callback"))
    _compare(commands.add_parser("compare", help="compare two saved outputs, such as one read on two builds"))
    _scopes(
        commands.add_parser("scopes", help="the bindings a function closes over, through the debugger (loopback only)")
    )
    _console(commands.add_parser("console", help="print a target's console messages"))


def add_run(sub) -> None:
    p = sub.add_parser("run", help="run a snippet in the client and print its JSON",
                       description="Run a snippet, or one expression, in the client and print its value as JSON.")
    p.add_argument("snippet", nargs="?", help="a snippet name (see --list) or a path to a .js file")
    p.add_argument("-e", "--expression", help="evaluate this expression instead; '-' reads it from standard input")
    p.add_argument("--target", help="alias (bp, qam, sjc, mainmenu), target id or a piece of its title")
    p.add_argument(
        "--arg", action="append", default=[], metavar="KEY=VALUE", help="a value the snippet reads as args.KEY"
    )
    p.add_argument("--max-kb", type=int, default=1024, help="largest reply accepted, in KiB (default 1024)")
    p.add_argument("--list", action="store_true", help="list the snippets")
    p.set_defaults(func=run_snippet)


def add_earlier(sub) -> None:
    probe_parser(sub.add_parser("probe", help="earlier name of `explore probe`"))
    diag_parser(sub.add_parser("diag", help="earlier name of `explore diag`"))


def probe_parser(p) -> None:
    p.add_argument("reads", nargs="?", metavar="READS.json", help="a reads file: runs the guarded probe")
    p.add_argument("--mode", choices=PROBE_MODES, help="a quick check of the project's page")
    p.add_argument("--level", choices=["N0", "N1", "N2", "N3"], default="N0")
    p.add_argument("--run-dir", default="", help="folder for audit.jsonl, targets.jsonl and results.jsonl")
    p.add_argument("--target-title", default="SharedJSContext", help="title of the one target the reads run in")
    p.add_argument("--boot-read", action="store_true", help="read right away instead of after a settled target list")
    p.set_defaults(func=probe)


def probe(args) -> int:
    if args.reads:
        return _guarded(args)
    from ..lib import run, selectors

    mode = args.mode or "smoke"
    try:
        value = run.run(f"probe/{mode}", args=selectors.probe_args())
    except (OSError, RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(run.show(value))
    return 2 if mode == "smoke" and not _passed(value) else 0


def _passed(value) -> bool:
    return isinstance(value, dict) and value.get("pass") is True


def _guarded(args) -> int:
    from ..lib import config
    from ..lib.reads import run_reads

    if args.mode:
        print("probe: --mode does not apply to a reads file", file=sys.stderr)
        return 2
    if not args.run_dir:
        print("probe: a reads file needs --run-dir", file=sys.stderr)
        return 2
    host, port = config.endpoint()
    return run_reads(
        args.reads, args.run_dir, args.level, host, port, title=args.target_title, boot_read=args.boot_read
    )


def run_snippet(args) -> int:
    from ..lib import run

    if args.list:
        print("\n".join(run.available()))
        return 0
    limit = args.max_kb * 1024
    if args.expression:
        return emit(lambda: _expression(args, limit))
    if not args.snippet:
        print("run: name a snippet, or pass --expression or --list", file=sys.stderr)
        return 2
    return emit(lambda: run.run(args.snippet, target=args.target, args=run.parse_args(args.arg), max_bytes=limit))


def _expression(args, limit: int):
    from ..lib import run

    text = sys.stdin.read() if args.expression == "-" else args.expression
    session = run.connect(args.target or run.DEFAULT_TARGET)
    try:
        return run.evaluate(session, text, max_bytes=limit)
    finally:
        session.close()


def _snippet_command(p, name: str, target: str, **fields) -> None:
    p.add_argument("--target", default=target, help=f"target to read (default {target})")
    p.set_defaults(func=lambda args: _explore(args, name, fields))


def _explore(args, name: str, fields: dict) -> int:
    from ..lib import run

    values = {key: getattr(args, attr) for key, attr in fields.items()}
    return emit(lambda: run.run(f"explore/{name}", target=args.target, args=values))


def _members(p) -> None:
    p.add_argument(
        "path", nargs="?", default="SteamClient", help="dotted path from the global object (default SteamClient)"
    )
    p.add_argument("--filter", default="", help="case-insensitive pattern the names must match")
    _snippet_command(p, "members", "sjc", path="path", filter="filter")


def _store(p) -> None:
    p.add_argument("path", help="dotted path from the global object")
    p.add_argument("--where", default="", metavar="FIELD=VALUE", help="for a list: the item whose FIELD is VALUE")
    p.add_argument("--filter", default="", help="case-insensitive pattern the field names must match")
    _snippet_command(p, "store", "sjc", path="path", where="where", filter="filter")


def _react(p) -> None:
    p.add_argument("selector", help="CSS selector of the element to start from")
    p.add_argument("--depth", type=int, default=25, help="how many levels up (default 25)")
    _snippet_command(p, "react", "sjc", selector="selector", depth="depth")


def _classes(p) -> None:
    p.add_argument("pattern", nargs="?", default="", help="case-insensitive pattern the class names must match")
    p.add_argument("--limit", type=int, default=500, help="most names listed (default 500)")
    _snippet_command(p, "classes", "bp", pattern="pattern", limit="limit")


def _elements(p) -> None:
    p.add_argument("selector", help="CSS selector")
    p.add_argument("--props", default="", help="comma-separated computed style properties")
    p.add_argument("--limit", type=int, default=20, help="most elements reported (default 20)")
    p.add_argument("--chain", type=int, default=0, help="ancestor levels reported with each element")
    _snippet_command(p, "elements", "sjc", selector="selector", props="props", limit="limit", chain="chain")


def _event(p) -> None:
    p.add_argument(
        "path", help="dotted path of a RegisterFor... method, such as SteamClient.System.RegisterForBatteryStateChanges"
    )
    p.add_argument("--seconds", type=float, default=2.0, help="how long to keep the callback (default 2)")
    p.add_argument("--target", default="sjc", help="target to read (default sjc)")
    p.set_defaults(func=event)


def event(args) -> int:
    from ..lib import run

    def produce():
        started = run.run("explore/event", target=args.target, args={"path": args.path, "action": "start"})
        if not started.get("started"):
            return started
        time.sleep(max(0.2, args.seconds))
        return run.run("explore/event", target=args.target, args={"path": args.path, "action": "collect"})

    return emit(produce)


def _compare(p) -> None:
    p.add_argument("before", help="JSON output saved from the first build")
    p.add_argument("after", help="JSON output of the same command on the second build")
    p.set_defaults(func=compare)


def compare(args) -> int:
    import json

    from ..lib.compare import compare as diff

    def load(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    return emit(lambda: diff(load(args.before), load(args.after)))


def _scopes(p) -> None:
    p.add_argument("path", help="dotted path of a function, such as someModule.someExport")
    p.add_argument("--target", default="sjc", help="target to read (default sjc)")
    p.add_argument("--limit", type=int, default=200, help="most bindings listed per scope (default 200)")
    p.set_defaults(func=scopes)


def scopes(args) -> int:
    from ..lib import config, run
    from ..lib.scopes import check_loopback, read

    def produce():
        check_loopback(*config.endpoint())
        session = run.connect(args.target)
        try:
            return read(session, args.path, args.limit)
        finally:
            session.close()

    return emit(produce)


def _console(p) -> None:
    p.add_argument("target", help="alias, target id or a piece of its title")
    p.add_argument("--duration", type=int, default=0, help="stop after N seconds (0: until Ctrl-C)")
    p.add_argument("--all", action="store_true", help="include log and info messages, not only warnings and errors")
    p.set_defaults(func=console)


def console(args) -> int:
    from ..lib import console as stream, run

    session = run.connect(args.target)
    try:
        return stream.follow(session, args.duration, args.all)
    finally:
        session.close()


def diag_parser(p) -> None:
    commands = p.add_subparsers(dest="diag_command", metavar="COMMAND")
    commands.required = True
    listed = commands.add_parser("list", help="list the scripts in DECKPROBE_DIAG_DIRS and --extra-dir")
    listed.add_argument("--extra-dir", default="", help="one more folder to look in")
    listed.set_defaults(func=diag_list)
    ran = commands.add_parser("run", help="run a script by name, or by a piece of a name that matches one script")
    ran.add_argument("script")
    ran.add_argument("--extra-dir", default="")
    ran.set_defaults(func=diag_run)


def diag_scripts(extra_dir: str) -> dict:
    from ..lib import config

    folders = config.path_list("DECKPROBE_DIAG_DIRS") + ([Path(extra_dir)] if extra_dir else [])
    found = {}
    for folder in filter(lambda f: f.is_dir(), folders):
        for path in sorted(folder.iterdir()):
            if path.is_file() and not path.name.startswith("_"):
                found.setdefault(path.name, path)
    return found


def diag_list(args) -> int:
    print("\n".join(diag_scripts(args.extra_dir)))
    return 0


def pick_script(scripts: dict, name: str):
    exact = [p for n, p in scripts.items() if name in (n, os.path.splitext(n)[0])]
    matches = exact or [p for n, p in scripts.items() if name in n]
    if len(matches) != 1:
        raise LookupError(f"{len(matches)} scripts match {name!r}: {', '.join(p.name for p in matches) or 'none'}")
    return matches[0]


def diag_run(args) -> int:
    try:
        path = pick_script(diag_scripts(args.extra_dir), args.script)
    except LookupError as e:
        print(f"diag: {e}", file=sys.stderr)
        return 2
    runner = [sys.executable] if path.suffix == ".py" else ["node"]
    return subprocess.run([*runner, str(path)]).returncode
