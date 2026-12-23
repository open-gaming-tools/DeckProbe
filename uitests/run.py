"""Run a project's UI test suites against a live client.

    python3 -m deckprobe.uitests.run --suites-dir DIR [--only suite,suite.test] [--out DIR] [--record bp|qam]
                                     [--tunnel]

Suites can use the shared actions in `deckprobe.uitests.lib.actions`.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

from ..lib import config, device
from .lib.runner import SUITES, run


def load_suites(folder: str) -> None:
    """Import every `*.py` in `folder` but those starting with `_`; the folder goes on the path so
    suites can import their `_` helpers."""
    path = Path(folder).resolve()
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    for file in sorted(path.glob("*.py")):
        if not file.name.startswith("_"):
            _load(file)


def _load(file: Path) -> None:
    spec = importlib.util.spec_from_file_location(f"_uitest_suite_{file.stem}", file)
    try:
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
    except Exception as e:  # a broken suite must not stop the others from loading
        print(f"[uitests] failed to load {file.name}: {e}", file=sys.stderr)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="deckprobe test ui", description="Run UI test suites on a live client.")
    p.add_argument("--host", help="debugger host (default DECK_CDP_HOST or 127.0.0.1)")
    p.add_argument("--port", type=int, default=0, help="debugger port (default DECK_CDP_PORT or 8080)")
    p.add_argument("--out", default="", help="output folder (default DECKPROBE_UITESTS_DIR or ~/.cache/deckprobe)")
    p.add_argument("--only", default="", help="comma-separated suite or suite.test names")
    p.add_argument("--list", action="store_true", help="list the suites and tests and exit")
    p.add_argument("--suites-dir", default=os.environ.get("DECKPROBE_UITESTS_SUITES_DIR", ""),
                   help="folder of suite files (default DECKPROBE_UITESTS_SUITES_DIR)")
    p.add_argument(
        "--record", choices=["bp", "qam"], help="record every test of this target to <out>/<suite>.<test>.mp4"
    )
    p.add_argument("--video-fps", type=int, default=10, help="frame rate of --record (default 10)")
    p.add_argument("--tunnel", action="store_true",
                   help="open the SSH tunnel to the device for the run when it is closed, and close it after")
    p.add_argument("--locale", default="en-US",
                   help="locale passed to DECKPROBE_LOCALE_HOOK before the tests; '' leaves the language alone")
    return p


def listing() -> int:
    for s in SUITES.values():
        print(s.name)
        print("\n".join(f"  - {name}" for name, _ in s.tests))
    return 0


def main(argv=None) -> int:
    config.bootstrap()
    args = parser().parse_args(argv)
    if args.suites_dir:
        load_suites(args.suites_dir)
    if args.list:
        return listing()
    host, port = config.endpoint()
    host, port = args.host or host, args.port or port
    out = (Path(args.out).expanduser() if args.out else config.output_dir("uitests")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    print(f"{host}:{port} -> {out}")
    only = [s.strip() for s in args.only.split(",") if s.strip()] or None
    with device.maybe_tunnel(args.tunnel, port):
        results = run(host, port, out, only=only, record=args.record, video_fps=args.video_fps, locale=args.locale)
    failed = sum(1 for r in results if r.status == "fail")
    print(f"\n{sum(1 for r in results if r.status == 'pass')} passed, {failed} failed (out of {len(results)})")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
