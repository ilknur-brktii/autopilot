"""Load and validate YAML config. ${VAR} and ${VAR:-default} are read from the environment."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List

import yaml

from .registry import SINKS, SOURCES, TRANSFORMS

ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

# Values read from the environment are treated as secrets and redacted from logs and errors.
SECRET_VALUES: set = set()


class ConfigError(ValueError):
    pass


def _expand(value: Any, missing: List[str]) -> Any:
    if isinstance(value, str):
        def repl(m):
            name, default = m.group(1), m.group(2)
            if name in os.environ:
                value = os.environ[name]
                if len(value) >= 6:
                    SECRET_VALUES.add(value)
                return value
            if default is not None:
                return default
            missing.append(name)
            return ""
        return ENV_PATTERN.sub(repl, value)
    if isinstance(value, list):
        return [_expand(v, missing) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, missing) for k, v in value.items()}
    return value


def load_config(path: Path | str, strict_env: bool = True) -> Dict[str, Any]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    missing: List[str] = []
    cfg = _expand(raw, missing)
    if missing and strict_env:
        raise ConfigError("missing environment variables: " + ", ".join(sorted(set(missing))))
    validate(cfg)
    return cfg


def _check_step(kind: str, step: Any, table: dict, where: str) -> None:
    if not isinstance(step, dict) or "type" not in step:
        raise ConfigError(f"{where}: each {kind} needs a 'type'")
    if step["type"] not in table:
        known = ", ".join(sorted(table))
        raise ConfigError(f"{where}: unknown {kind} type '{step['type']}'. Known: {known}")


def validate(cfg: Dict[str, Any]) -> None:
    from . import sinks as _sinks, sources as _sources, transforms as _transforms  # noqa: F401  register built-ins
    jobs = cfg.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ConfigError("config needs a non-empty 'jobs' list")
    names = set()
    for i, job in enumerate(jobs):
        where = f"jobs[{i}]"
        if not isinstance(job, dict) or not job.get("name"):
            raise ConfigError(f"{where}: every job needs a 'name'")
        if job["name"] in names:
            raise ConfigError(f"{where}: duplicate job name '{job['name']}'")
        names.add(job["name"])
        where = f"job '{job['name']}'"
        _check_step("source", job.get("source"), SOURCES, where)
        for t in job.get("transforms", []) or []:
            _check_step("transform", t, TRANSFORMS, where)
        sinks = job.get("sinks") or []
        if not sinks:
            raise ConfigError(f"{where}: needs at least one sink")
        for s in sinks:
            _check_step("sink", s, SINKS, where)
