"""Runs jobs: source -> transforms -> sinks, with state committed only on success."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import sinks as _sinks, sources as _sources, transforms as _transforms  # noqa: F401  (register plugins)
from .context import JobContext
from .redact import redact
from .registry import SINKS, SOURCES, TRANSFORMS
from .state import StateStore

log = logging.getLogger("autopilot")


@dataclass
class JobResult:
    name: str
    ok: bool
    fetched: int = 0
    emitted: int = 0
    new: int = 0
    changed: int = 0
    sink_results: Dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None
    seconds: float = 0.0


def run_job(job: Dict, state: StateStore, dry_run: bool = False, defaults: Optional[Dict] = None) -> JobResult:
    defaults = defaults or {}
    name = job["name"]
    ctx = JobContext(name=name, state=state, dry_run=dry_run,
                     respect_robots=job.get("respect_robots", defaults.get("respect_robots", True)))
    started = time.time()
    result = JobResult(name=name, ok=False)
    try:
        src = job["source"]
        items = SOURCES[src["type"]](src, ctx)
        result.fetched = len(items)
        log.info("[%s] fetched %d item(s) from %s", name, len(items), src["type"])

        for step in job.get("transforms", []) or []:
            before = len(items)
            items = TRANSFORMS[step["type"]](items, step, ctx)
            log.debug("[%s] %s: %d -> %d", name, step["type"], before, len(items))

        result.emitted = len(items)
        result.new = len(ctx.changes["new"])
        result.changed = len(ctx.changes["changed"])

        for i, s in enumerate(job["sinks"]):
            label = f"{s['type']}#{i}" if len(job["sinks"]) > 1 else s["type"]
            result.sink_results[label] = SINKS[s["type"]](items, s, ctx)
            log.info("[%s] %s: %s", name, label, result.sink_results[label])

        if dry_run:
            state.rollback()   # dry runs must not change what the next real run considers "new"
        else:
            state.commit()
        result.ok = True
    except Exception as exc:
        state.rollback()       # a failed delivery means items stay "new" and are retried next time
        result.error = redact(f"{type(exc).__name__}: {exc}")
        log.error("[%s] failed: %s", name, result.error)
    finally:
        result.seconds = round(time.time() - started, 2)
        if not dry_run:
            state.record_run(name, started, "ok" if result.ok else "error", result.fetched,
                             result.new, result.changed, result.error or "")
    return result


def run_all(cfg: Dict, state: StateStore, only: Optional[List[str]] = None, dry_run: bool = False) -> List[JobResult]:
    defaults = cfg.get("defaults", {})
    results = []
    for job in cfg["jobs"]:
        if only and job["name"] not in only:
            continue
        if job.get("enabled", True) is False:
            log.info("[%s] disabled, skipping", job["name"])
            continue
        results.append(run_job(job, state, dry_run=dry_run, defaults=defaults))
    return results
