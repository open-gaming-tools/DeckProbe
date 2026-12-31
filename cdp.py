#!/usr/bin/env python3
"""The earlier entry point for quick debugger work, kept until the next minor version.

    cdp.py targets | eval TARGET EXPR | screenshot TARGET OUT | click TARGET TEXT
    cdp.py console TARGET [--duration N] [--all]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cli  # noqa: E402

EARLIER = {
    "targets": ["device", "targets"],
    "eval": ["run", "--target"],
    "screenshot": ["capture", "shot"],
    "click": ["test", "click"],
    "console": ["explore", "console"],
}


def translate(argv):
    if not argv or argv[0] not in EARLIER:
        raise SystemExit(__doc__)
    if argv[0] == "eval" and len(argv) >= 3:
        return [*EARLIER["eval"], argv[1], "--expression", argv[2], *argv[3:]]
    return [*EARLIER[argv[0]], *argv[1:]]


if __name__ == "__main__":
    sys.exit(cli.main(translate(sys.argv[1:])))
