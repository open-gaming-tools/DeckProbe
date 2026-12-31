#!/usr/bin/env python3
"""DeckProbe's command line: `deckprobe --help` lists the groups."""
import argparse
import importlib
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
GROUPS = ("device", "capture", "measure", "test", "explore", "config")


def package():
    """This checkout as the `deckprobe` package, whatever its folder is called."""
    if "deckprobe" not in sys.modules:
        module = types.ModuleType("deckprobe")
        module.__path__ = [HERE]
        sys.modules["deckprobe"] = module
    return sys.modules["deckprobe"]


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="deckprobe",
        description="Work against a live Steam client through its debugger port.",
        epilog="The earlier commands probe, diag, screenshot and video still work.",
    )
    top.add_argument(
        "--allow-lan",
        action="store_true",
        help="let commands reach a debugger outside loopback; the guarded probe and explore scopes still refuse",
    )
    sub = top.add_subparsers(dest="group", metavar="GROUP")
    for name in GROUPS:
        importlib.import_module(f"deckprobe.commands.{name}").add(sub)
    explore = importlib.import_module("deckprobe.commands.explore")
    explore.add_run(sub)
    explore.add_earlier(sub)
    importlib.import_module("deckprobe.commands.capture").add_earlier(sub)
    return top


def forwarded(argv: list):
    """Commands that parse their own arguments get them untouched; None for every other command."""
    for name in ("capture", "test"):
        for prefix, handler in importlib.import_module(f"deckprobe.commands.{name}").FORWARDS.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return handler(argv[len(prefix):])
    return None


def main(argv=None) -> int:
    package()
    from deckprobe.lib import config

    config.bootstrap()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--allow-lan"]:
        os.environ["DECKPROBE_ALLOW_LAN"] = "1"
        argv = argv[1:]
    code = forwarded(argv)
    if code is not None:
        return code
    top = parser()
    args = top.parse_args(argv)
    if not hasattr(args, "func"):
        top.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
