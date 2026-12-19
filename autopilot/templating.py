"""Safe string templates: "{title} is now {price}" with missing keys left visible."""
from __future__ import annotations

import string
from typing import Any, Dict, List


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


_formatter = string.Formatter()


def render(template: str, values: Dict[str, Any]) -> str:
    values = {k: ("-" if v is None else v) for k, v in values.items()}
    try:
        return _formatter.vformat(template, (), _SafeDict(values))
    except (ValueError, IndexError):
        return template


def render_batch(header: str, item_template: str, items: List[dict], footer: str = "",
                 extra: Dict[str, Any] | None = None, max_items: int = 30) -> str:
    extra = dict(extra or {})
    extra.setdefault("count", len(items))
    lines = [render(header, extra)] if header else []
    for item in items[:max_items]:
        lines.append(render(item_template, {**extra, **item}))
    if len(items) > max_items:
        lines.append(f"... and {len(items) - max_items} more")
    if footer:
        lines.append(render(footer, extra))
    return "\n".join(lines)
