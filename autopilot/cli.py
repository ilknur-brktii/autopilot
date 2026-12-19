"""autopilot run | validate | history | plugins"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from typing import List, Optional

from . import __version__
from .config import ConfigError, load_config
from .registry import SINKS, SOURCES, TRANSFORMS
from .runner import run_all
from .state import StateStore


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="autopilot", description="Config-driven data automations with change detection.")
    p.add_argument("--version", action="version", version=f"autopilot {__version__}")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="Run jobs from a config file")
    r.add_argument("config")
    r.add_argument("--job", action="append", help="Run only this job (repeatable)")
    r.add_argument("--dry-run", action="store_true", help="Fetch and transform, but print instead of sending")
    r.add_argument("--state", default=".autopilot/state.db")

    v = sub.add_parser("validate", help="Check a config file without running it")
    v.add_argument("config")

    h = sub.add_parser("history", help="Show recent runs")
    h.add_argument("--state", default=".autopilot/state.db")
    h.add_argument("-n", type=int, default=15)

    sub.add_parser("plugins", help="List available sources, transforms and sinks")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    if args.cmd == "plugins":
        from . import runner  # noqa: F401  ensures plugins are registered
        print("sources:    " + ", ".join(sorted(SOURCES)))
        print("transforms: " + ", ".join(sorted(TRANSFORMS)))
        print("sinks:      " + ", ".join(sorted(SINKS)))
        return 0

    if args.cmd == "history":
        state = StateStore(args.state)
        for job, started, status, items, new, changed, msg in state.last_runs(args.n):
            ts = datetime.fromtimestamp(started).strftime("%Y-%m-%d %H:%M")
            print(f"{ts}  {status:<5}  {job:<24} items={items} new={new} changed={changed} {msg}")
        return 0

    from . import runner  # noqa: F401
    try:
        cfg = load_config(args.config, strict_env=(args.cmd == "run" and not getattr(args, "dry_run", False)))
    except (ConfigError, OSError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.cmd == "validate":
        print(f"OK: {len(cfg['jobs'])} job(s): " + ", ".join(j["name"] for j in cfg["jobs"]))
        return 0

    state = StateStore(args.state)
    results = run_all(cfg, state, only=args.job, dry_run=args.dry_run)
    print()
    for res in results:
        mark = "OK " if res.ok else "ERR"
        print(f"{mark} {res.name:<24} fetched={res.fetched} emitted={res.emitted} "
              f"new={res.new} changed={res.changed} {res.seconds}s" + (f"  {res.error}" if res.error else ""))
    state.close()
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
