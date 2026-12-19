"""Transforms take a list of items and return a new list."""
from __future__ import annotations

import operator
import re
from typing import Any, Callable, Dict, List

from .context import JobContext
from .registry import transform
from .state import fingerprint

def _cmp(op):
    """Comparisons that return False instead of crashing on None or mismatched types."""
    def run(a, b):
        if a is None:
            return False
        try:
            return op(a, b)
        except TypeError:
            na, nb = parse_number(a), parse_number(b)
            return na is not None and nb is not None and op(na, nb)
    return run


OPS: Dict[str, Callable[[Any, Any], bool]] = {
    "eq": operator.eq, "ne": operator.ne,
    "lt": _cmp(operator.lt), "le": _cmp(operator.le),
    "gt": _cmp(operator.gt), "ge": _cmp(operator.ge),
    "contains": lambda a, b: a is not None and str(b).lower() in str(a).lower(),
    "not_contains": lambda a, b: a is None or str(b).lower() not in str(a).lower(),
    "matches": lambda a, b: a is not None and re.search(str(b), str(a), re.I) is not None,
    "exists": lambda a, b: (a not in (None, "")) == bool(b),
}


def parse_number(value: Any) -> Any:
    """'1.299,90 TL' -> 1299.9, '$1,299.90' -> 1299.9. Returns None if no number is found."""
    if value is None or isinstance(value, (int, float)):
        return value
    s = re.sub(r"[^\d,.\-]", "", str(value))
    if not s or s in "-.,":
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")   # 1.299,90
        else:
            s = s.replace(",", "")                     # 1,299.90
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", ".") if len(tail) != 3 else s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    elif "." in s and len(s.rpartition(".")[2]) == 3:
        s = s.replace(".", "")                         # 7.250 -> thousands separator
    try:
        return float(s)
    except ValueError:
        return None


@transform("parse_number")
def t_parse_number(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """fields: [price, rating]"""
    for row in items:
        for f in cfg.get("fields", []):
            row[f] = parse_number(row.get(f))
    return items


@transform("filter")
def t_filter(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """
    where:                       # all conditions must match
      - {field: price, op: lt, value: 500}
      - {field: title, op: contains, value: laptop}
    """
    conds = cfg.get("where", [])
    for c in conds:
        if c.get("op", "eq") not in OPS:
            raise ValueError(f"unknown filter op '{c.get('op')}'. Known: {', '.join(OPS)}")

    def ok(row):
        return all(OPS[c.get("op", "eq")](row.get(c["field"]), c.get("value")) for c in conds)
    return [r for r in items if ok(r)]


@transform("select")
def t_select(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """fields: [title, price, link]"""
    keep = cfg["fields"]
    return [{k: r.get(k) for k in keep} for r in items]


@transform("rename")
def t_rename(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """map: {old_name: new_name}"""
    mapping = cfg["map"]
    return [{mapping.get(k, k): v for k, v in r.items()} for r in items]


@transform("set")
def t_set(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """values: {source: "Store A"}  Adds constant fields."""
    return [{**r, **cfg.get("values", {})} for r in items]


@transform("sort")
def t_sort(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """by: price  desc: false"""
    key = cfg["by"]
    desc = bool(cfg.get("desc"))
    present = [r for r in items if r.get(key) is not None]
    missing = [r for r in items if r.get(key) is None]   # items without the field always go last
    try:
        present.sort(key=lambda r: r[key], reverse=desc)
    except TypeError:
        present.sort(key=lambda r: str(r[key]), reverse=desc)
    return present + missing


@transform("limit")
def t_limit(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """count: 10"""
    return items[: int(cfg["count"])]


@transform("dedupe")
def t_dedupe(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """key: link"""
    seen, out = set(), []
    for r in items:
        k = r.get(cfg["key"])
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


@transform("diff")
def t_diff(items: List[dict], cfg: Dict, ctx: JobContext) -> List[dict]:
    """
    Keep only items that are new or changed since the last run.
      key: link                 # what identifies an item
      watch: [price]            # fields that count as a change (default: whole item)
      emit: new_and_changed     # new | changed | new_and_changed
    Changed items get 'previous_<field>' values so templates can show "was X, now Y".
    """
    key_field = cfg["key"]
    watch = cfg.get("watch")
    emit = cfg.get("emit", "new_and_changed")
    out: List[dict] = []
    for row in items:
        key = row.get(key_field)
        if key in (None, ""):
            continue
        key = str(key)
        fp = fingerprint(row, watch)
        prev = ctx.state.get(ctx.name, key)
        if prev is None:
            row["_change"] = "new"
            for f in (watch or []):
                row.setdefault(f"previous_{f}", None)   # so templates show "-" instead of a placeholder
            ctx.changes["new"].append(row)
            if emit in ("new", "new_and_changed"):
                out.append(row)
        elif prev["fingerprint"] != fp:
            row["_change"] = "changed"
            for f in list(watch or row.keys()):
                if f.startswith("_"):
                    continue
                row[f"previous_{f}"] = prev["data"].get(f)
            ctx.changes["changed"].append(row)
            if emit in ("changed", "new_and_changed"):
                out.append(row)
        clean = {k: v for k, v in row.items() if not k.startswith("_") and not k.startswith("previous_")}
        ctx.state.put(ctx.name, key, fp, clean)
    return out
