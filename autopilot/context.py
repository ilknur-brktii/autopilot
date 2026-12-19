from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List

from .state import StateStore


@dataclass
class JobContext:
    name: str
    state: StateStore
    dry_run: bool = False
    respect_robots: bool = True
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("autopilot"))
    stats: Dict[str, Any] = field(default_factory=dict)
    # Filled by the diff transform so sinks can say "3 new, 1 changed".
    changes: Dict[str, List[dict]] = field(default_factory=lambda: {"new": [], "changed": []})
