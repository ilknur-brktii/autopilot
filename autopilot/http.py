"""Shared HTTP session: retries with backoff, polite user agent and optional robots.txt check."""
from __future__ import annotations

import os
import time
import urllib.robotparser
from functools import lru_cache
from typing import Optional
from urllib.parse import urlparse

import requests

# Identify yourself honestly. Set AUTOPILOT_USER_AGENT to include your repo or contact URL.
USER_AGENT = os.environ.get("AUTOPILOT_USER_AGENT", "autopilot/0.1")
_session: Optional[requests.Session] = None


class RobotsDisallowed(RuntimeError):
    pass


def session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        s.headers["User-Agent"] = USER_AGENT
        _session = s
    return _session


@lru_cache(maxsize=64)
def _robots_for(base: str) -> urllib.robotparser.RobotFileParser:
    rp = urllib.robotparser.RobotFileParser()
    try:
        resp = session().get(base + "/robots.txt", timeout=10)
        rp.parse(resp.text.splitlines() if resp.status_code == 200 else [])
    except requests.RequestException:
        rp.parse([])
    return rp


def allowed_by_robots(url: str) -> bool:
    p = urlparse(url)
    return _robots_for(f"{p.scheme}://{p.netloc}").can_fetch(USER_AGENT, url)


def get(url: str, *, headers=None, params=None, timeout: int = 20, retries: int = 3,
        respect_robots: bool = True) -> requests.Response:
    if respect_robots and not allowed_by_robots(url):
        raise RobotsDisallowed(f"robots.txt disallows fetching {url}")
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        try:
            resp = session().get(url, headers=headers, params=params, timeout=timeout)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                wait = float(resp.headers.get("Retry-After", 2 ** attempt))
                time.sleep(min(wait, 30))
                continue
            resp.raise_for_status()
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
    raise last_exc  # type: ignore[misc]


def post(url: str, *, json=None, data=None, timeout: int = 20) -> requests.Response:
    resp = session().post(url, json=json, data=data, timeout=timeout)
    resp.raise_for_status()
    return resp
