"""Run a project's video scenarios and write the recordings.

    python3 -m deckprobe.videos.run --scenarios-dir DIR [--only a,b] [--out DIR] [--video-fps N] [--mask SEL]

Scenarios use the same `@register(name)` shape as the screenshot ones and record with
`videos.lib.capture.record`. Recordings can show account, friends and library data.
"""
from __future__ import annotations

import os

from ..lib import config, scenarios
from ..screenshots.lib.cdp import list_targets, open_session
from ..screenshots.run import parser as screenshot_parser, prepare, target
from .lib.registry import ALL_SCENARIOS


def parser():
    p = screenshot_parser()
    p.prog = "deckprobe capture video"
    p.description = "Run video scenarios."
    p.set_defaults(scenarios_dir=os.environ.get("DECKPROBE_VIDEOS_SCENARIOS_DIR", ""))
    p.add_argument("--video-fps", type=int, default=10, help="frame rate of the MP4 (default 10)")
    return p


def main(argv=None) -> int:
    config.bootstrap()
    args = parser().parse_args(argv)
    os.environ["DECKPROBE_VIDEO_FPS"] = str(args.video_fps)
    prepare(args, "videos", "DECKPROBE_VIDEOS_LOCALE")
    if args.list:
        print("\n".join(name for name, _ in ALL_SCENARIOS))
        return 0
    host, port, out = target(args, "videos")
    print(f"{host}:{port} -> {out}")
    print(f"targets: {[t.get('title', '?') for t in list_targets(host, port)]}")
    sjc = open_session(host, port, "SharedJSContext")
    try:
        outcome = scenarios.run_all(ALL_SCENARIOS, scenarios.only_set(args.only), lambda fn: fn(sjc, host, port, out))
    finally:
        sjc.close()
    return scenarios.report(outcome, "videos")


if __name__ == "__main__":
    raise SystemExit(main())
