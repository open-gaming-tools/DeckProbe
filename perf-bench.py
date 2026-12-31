#!/usr/bin/env python3
"""The earlier entry point of `deckprobe measure perf`, kept until the next minor version."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cli  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:]
    sys.exit(cli.main(["measure", "perf", *(argv[1:] if argv[:1] == ["--"] else argv)]))
