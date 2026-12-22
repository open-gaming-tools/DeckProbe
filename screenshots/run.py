"""Run a project's screenshot scenarios and write the captures.

    python3 -m deckprobe.screenshots.run --scenarios-dir DIR [--only a,b] [--out DIR] [--mask SEL]

Each scenario is a function decorated with `@register(name)` that writes its PNGs and returns
them by name. Captures can show account, friends and library data: keep them out of a repo, or
mask what they should not show.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from ..lib import config, scenarios
from .lib.cdp import list_targets, open_session
from .lib.registry import ALL_SCENARIOS


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="deckprobe capture screenshot", description="Run screenshot scenarios.")
    p.add_argument("--host", help="debugger host (default DECK_CDP_HOST or 127.0.0.1)")
    p.add_argument("--port", type=int, default=0, help="debugger port (default DECK_CDP_PORT or 8080)")
    p.add_argument("--out", default="", help="output folder (default DECKPROBE_SCREENSHOTS_DIR or ~/.cache/deckprobe)")
    p.add_argument("--only", default="", help="comma-separated scenario names (default: all)")
    p.add_argument("--list", action="store_true", help="list the scenarios and exit")
    p.add_argument("--scenarios-dir", default=os.environ.get("DECKPROBE_SCREENSHOTS_SCENARIOS_DIR", ""),
                   help="folder of scenario files (default DECKPROBE_SCREENSHOTS_SCENARIOS_DIR)")
    p.add_argument("--locale", default="", help="locale for scenarios that read DECKPROBE_SCREENSHOTS_LOCALE")
    p.add_argument("--mask", action="append", default=[], metavar="SELECTOR",
                   help="black out elements matching SELECTOR in every capture (repeatable)")
    return p


def prepare(args: argparse.Namespace, label: str, locale_key: str) -> None:
    if args.locale:
        os.environ[locale_key] = args.locale
    if args.mask:
        os.environ["DECKPROBE_MASK_SELECTORS"] = ",".join(
            filter(None, [os.environ.get("DECKPROBE_MASK_SELECTORS"), *args.mask])
        )
    if args.scenarios_dir:
        scenarios.load(args.scenarios_dir, label)


def target(args: argparse.Namespace, kind: str):
    host, port = config.endpoint()
    out = Path(args.out).expanduser() if args.out else config.output_dir(kind)
    out.mkdir(parents=True, exist_ok=True)
    return args.host or host, args.port or port, out.resolve()


def main(argv=None) -> int:
    config.bootstrap()
    args = parser().parse_args(argv)
    prepare(args, "screenshots", "DECKPROBE_SCREENSHOTS_LOCALE")
    if args.list:
        print("\n".join(name for name, _ in ALL_SCENARIOS))
        return 0
    host, port, out = target(args, "screenshots")
    print(f"{host}:{port} -> {out}")
    print(f"targets: {[t.get('title', '?') for t in list_targets(host, port)]}")
    sjc = open_session(host, port, "SharedJSContext")
    try:
        outcome = scenarios.run_all(ALL_SCENARIOS, scenarios.only_set(args.only), lambda fn: fn(sjc, host, port, out))
    finally:
        sjc.close()
    return scenarios.report(outcome, "screenshots")


if __name__ == "__main__":
    raise SystemExit(main())
