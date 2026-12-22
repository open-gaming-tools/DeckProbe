"""`test`: UI suites, clicks and key presses on a live client."""
import argparse
import os
import subprocess
import sys

from . import emit

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def add(sub) -> None:
    group = sub.add_parser("test", help="UI suites, clicks and key presses", description="Drive a live client.")
    commands = group.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True
    # `ui` and `keys` are listed for --help only: `cli.forwarded` hands them their arguments untouched.
    ui = commands.add_parser("ui", help="run a project's UI test suites", add_help=False)
    ui.add_argument("arguments", nargs=argparse.REMAINDER, help="see `deckprobe test ui --help`")
    _click(commands.add_parser("click", help="click the element showing a text, with a real mouse click"))
    _keys(
        commands.add_parser(
            "keys", help="press a few keys on the device (deck) or the Mac client (mac)", add_help=False
        )
    )


def _ui(rest) -> int:
    from ..uitests import run

    return run.main(rest)


def _click(p) -> None:
    p.add_argument("target", help="alias, target id or a piece of its title")
    p.add_argument("text", help="the element's text (case-insensitive, whole text after trimming)")
    p.set_defaults(func=click)


def click(args) -> int:
    from ..lib import run

    def produce():
        rect = run.run("explore/text-box", target=args.target, args={"text": args.text})
        if not rect:
            raise LookupError(f"no visible element shows {args.text!r}")
        session = run.connect(args.target)
        try:
            x, y = rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2
            for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                session.call(
                    "Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1}
                )
        finally:
            session.close()
        return {"clicked": args.text, "x": round(x), "y": round(y)}

    try:
        return emit(produce)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def _keys(p) -> None:
    p.add_argument("where", choices=["deck", "mac"])
    p.add_argument("arguments", nargs=argparse.REMAINDER, help="see `deckprobe test keys deck --help`")


def keys_mac(rest) -> int:
    return subprocess.run([sys.executable, os.path.join(HERE, "tools", "operator_keys_mac.py"), *rest]).returncode


def keys_deck(rest) -> int:
    import importlib

    from ..lib import config

    return importlib.import_module("deckprobe.tools.operator_keys_deck").main(rest, config.sudo_password())


FORWARDS = {
    ("test", "ui"): _ui,
    ("test", "keys", "deck"): keys_deck,
    ("test", "keys", "mac"): keys_mac,
}
