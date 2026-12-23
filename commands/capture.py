"""`capture`: screenshots and recordings. Captures can show account, friends and library data;
they go to the user's cache unless an output folder is named, and `--mask` blacks out elements
(selectors, or the sets `@account` and `@layout`)."""
import argparse

from . import emit


def add(sub) -> None:
    group = sub.add_parser("capture", help="screenshots and recordings", description="Screenshots and recordings.")
    commands = group.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True
    _forward(
        commands.add_parser("screenshot", help="run a project's screenshot scenarios", add_help=False), "screenshots"
    )
    _forward(commands.add_parser("video", help="run a project's video scenarios", add_help=False), "videos")
    _shot(commands.add_parser("shot", help="save one PNG of a target"))
    _composite(commands.add_parser("composite", help="save the whole screen as the device's compositor draws it"))


def add_earlier(sub) -> None:
    _forward(sub.add_parser("screenshot", help="earlier name of `capture screenshot`", add_help=False), "screenshots")
    _forward(sub.add_parser("video", help="earlier name of `capture video`", add_help=False), "videos")


def _forward(p, package: str) -> None:
    # Listed for --help only: `cli.forwarded` hands these commands their arguments untouched.
    p.add_argument("arguments", nargs=argparse.REMAINDER, help="the runner's own options; see its --help")


def _runner(package: str):
    def run(rest) -> int:
        import importlib

        return importlib.import_module(f"deckprobe.{package}.run").main(rest)

    return run


FORWARDS = {
    ("capture", "screenshot"): _runner("screenshots"),
    ("capture", "video"): _runner("videos"),
    ("screenshot",): _runner("screenshots"),
    ("video",): _runner("videos"),
}


def _shot(p) -> None:
    p.add_argument("target", help="alias, target id or a piece of its title")
    p.add_argument("output", help="PNG path")
    p.add_argument(
        "--mask", action="append", default=[], metavar="SELECTOR", help="black out matching elements (repeatable)"
    )
    p.set_defaults(func=shot)


def shot(args) -> int:
    import base64
    from pathlib import Path

    from ..lib import mask, run

    def produce():
        session = run.connect(args.target)
        try:
            with mask.masked(session, mask.selectors(args.mask)):
                data = session.call("Page.captureScreenshot", {"format": "png"}).get("result", {}).get("data", "")
        finally:
            session.close()
        Path(args.output).write_bytes(base64.b64decode(data))
        return {"saved": args.output}

    return emit(produce)


def _composite(p) -> None:
    p.add_argument("output", help="PNG path")
    p.add_argument("--ssh", default="", metavar="USER@HOST", help="the device (default DECK_USER@DECK_HOST)")
    p.add_argument(
        "--mask", action="append", default=[], metavar="SELECTOR", help="black out matching elements (repeatable)"
    )
    p.add_argument("--mask-target", action="append", default=[], metavar="TARGET",
                   help="where the masks go (repeatable; default bp and qam)")
    p.set_defaults(func=composite)


def composite(args) -> int:
    from pathlib import Path

    from ..lib import composite as screen, mask

    def produce():
        where = args.mask_target or ["bp", "qam"]
        saved = screen.capture(Path(args.output), where, mask.selectors(args.mask), args.ssh)
        return {"saved": str(saved)}

    return emit(produce)
