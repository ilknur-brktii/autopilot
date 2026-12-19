"""Plugin registry. New sources, transforms and sinks register themselves with a decorator."""
from __future__ import annotations

from typing import Callable, Dict

SOURCES: Dict[str, Callable] = {}
TRANSFORMS: Dict[str, Callable] = {}
SINKS: Dict[str, Callable] = {}


def _register(table: Dict[str, Callable], name: str):
    def deco(fn: Callable) -> Callable:
        if name in table:
            raise ValueError(f"duplicate plugin name: {name}")
        table[name] = fn
        return fn
    return deco


def source(name: str):
    return _register(SOURCES, name)


def transform(name: str):
    return _register(TRANSFORMS, name)


def sink(name: str):
    return _register(SINKS, name)
