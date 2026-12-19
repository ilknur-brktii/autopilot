"""Sources produce a list of items (plain dicts)."""
from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from defusedxml import ElementTree as ET

from . import http
from .context import JobContext
from .registry import source


def dig(data: Any, path: str) -> Any:
    """Follow a dotted path like 'data.items' or 'results.0.price'."""
    if not path:
        return data
    for part in path.split("."):
        if isinstance(data, list):
            try:
                data = data[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
    return data


@source("http_json")
def http_json(cfg: Dict, ctx: JobContext) -> List[dict]:
    """
    url: https://api.example.com/items
    items_path: data.items        # where the list lives in the response
    fields: {name: title, price: pricing.amount}   # optional renaming / picking
    headers: {Authorization: "Bearer ${TOKEN}"}
    """
    resp = http.get(cfg["url"], headers=cfg.get("headers"), params=cfg.get("params"),
                    respect_robots=False)  # APIs are meant to be called by programs
    data = dig(resp.json(), cfg.get("items_path", ""))
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError(f"items_path '{cfg.get('items_path')}' did not point to a list")
    fields = cfg.get("fields")
    if fields:
        return [{out: dig(row, src) for out, src in fields.items()} for row in data]
    return [row if isinstance(row, dict) else {"value": row} for row in data]


@source("rss")
def rss(cfg: Dict, ctx: JobContext) -> List[dict]:
    """url: https://example.com/feed.xml  (RSS 2.0 and Atom)"""
    resp = http.get(cfg["url"], respect_robots=ctx.respect_robots)
    root = ET.fromstring(resp.content)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    items: List[dict] = []
    for node in root.iter("item"):
        items.append({
            "title": (node.findtext("title") or "").strip(),
            "link": (node.findtext("link") or "").strip(),
            "published": (node.findtext("pubDate") or "").strip(),
            "summary": (node.findtext("description") or "").strip(),
            "id": (node.findtext("guid") or node.findtext("link") or "").strip(),
        })
    for node in root.findall("atom:entry", ns):
        link = node.find("atom:link", ns)
        items.append({
            "title": (node.findtext("atom:title", default="", namespaces=ns)).strip(),
            "link": link.get("href", "") if link is not None else "",
            "published": (node.findtext("atom:updated", default="", namespaces=ns)).strip(),
            "summary": (node.findtext("atom:summary", default="", namespaces=ns)).strip(),
            "id": (node.findtext("atom:id", default="", namespaces=ns)).strip(),
        })
    limit = cfg.get("limit")
    return items[:limit] if limit else items


def _extract(el, spec: str):
    """spec examples: 'h2.title' (text), 'a@href' (attribute), '@data-price' (attribute of item itself)."""
    selector, _, attr = spec.partition("@")
    target = el.select_one(selector) if selector else el
    if target is None:
        return None
    if attr:
        return target.get(attr)
    return target.get_text(" ", strip=True)


@source("html")
def html(cfg: Dict, ctx: JobContext) -> List[dict]:
    """
    url: https://example.com/products
    items: div.product              # CSS selector for each item
    fields: {title: h2, price: .price, link: a@href}
    """
    resp = http.get(cfg["url"], headers=cfg.get("headers"), respect_robots=ctx.respect_robots)
    soup = BeautifulSoup(resp.text, "html.parser")
    nodes = soup.select(cfg["items"]) if cfg.get("items") else [soup]
    fields = cfg.get("fields") or {"text": ""}
    out = [{name: _extract(node, spec) for name, spec in fields.items()} for node in nodes]
    base = cfg["url"]
    for row in out:
        for k, v in row.items():
            if isinstance(v, str) and k in ("link", "url", "href", "image") and not v.startswith(("http://", "https://")):
                row[k] = urljoin(base, v)
    return out


@source("csv")
def csv_source(cfg: Dict, ctx: JobContext) -> List[dict]:
    """path: data.csv  or  url: https://example.com/export.csv"""
    if cfg.get("url"):
        text = http.get(cfg["url"], respect_robots=ctx.respect_robots).text
    else:
        text = Path(cfg["path"]).read_text(encoding=cfg.get("encoding", "utf-8"))
    return list(csv.DictReader(io.StringIO(text), delimiter=cfg.get("delimiter", ",")))


@source("static")
def static(cfg: Dict, ctx: JobContext) -> List[dict]:
    """items: [...]  Handy for testing sinks and templates."""
    return list(cfg.get("items", []))
