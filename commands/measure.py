"""`measure`: mount time, frame gaps and heap of a project's page."""
import json
import sys


def add(sub) -> None:
    group = sub.add_parser("measure", help="timings and memory of a project's page", description="Timings and memory.")
    commands = group.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True
    perf_parser(commands.add_parser("perf", help="mount time, longest frame gap and heap, from a perf config"))


def perf_parser(p) -> None:
    p.add_argument(
        "--config", default="", help="perf config (default DECKPROBE_PERF_BENCH_CONFIG or perf-bench.config.json)"
    )
    p.add_argument("--host", default="")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--target", default="Big Picture", help="piece of the target's title (default Big Picture)")
    p.add_argument("--runs", type=int, default=3, help="how many times the page is measured (default 3)")
    p.add_argument("--json-out", default="", help="also write the numbers to this file")
    p.set_defaults(func=perf)


def perf(args) -> int:
    from ..lib import config, perf as bench

    host, port = config.endpoint()
    data = bench.bench(
        bench.load_config(args.config or None), args.host or host, args.port or port, args.target, args.runs
    )
    print(bench.summary(data))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        print(f"[perf] JSON -> {args.json_out}", file=sys.stderr)
    return 0 if bench.passed(data) else 1
