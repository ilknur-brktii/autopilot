"""Tiny SQLite store that remembers what each job has already seen."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Dict, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    job TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    data TEXT NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    PRIMARY KEY (job, key)
);
CREATE TABLE IF NOT EXISTS runs (
    job TEXT NOT NULL,
    started REAL NOT NULL,
    finished REAL,
    status TEXT,
    items INTEGER,
    new INTEGER,
    changed INTEGER,
    message TEXT
);
"""


def fingerprint(item: dict, fields=None) -> str:
    payload = {k: item.get(k) for k in fields} if fields else item
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class StateStore:
    def __init__(self, path: Path | str = ".autopilot/state.db"):
        self.path = Path(path)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.executescript(SCHEMA)

    def get(self, job: str, key: str) -> Optional[Dict]:
        row = self.conn.execute(
            "SELECT fingerprint, data FROM items WHERE job=? AND key=?", (job, key)
        ).fetchone()
        if not row:
            return None
        return {"fingerprint": row[0], "data": json.loads(row[1])}

    def put(self, job: str, key: str, fp: str, item: dict) -> None:
        now = time.time()
        self.conn.execute(
            """INSERT INTO items(job, key, fingerprint, data, first_seen, last_seen)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(job, key) DO UPDATE SET fingerprint=excluded.fingerprint,
               data=excluded.data, last_seen=excluded.last_seen""",
            (job, key, fp, json.dumps(item, default=str), now, now),
        )

    def count(self, job: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM items WHERE job=?", (job,)).fetchone()[0]

    def record_run(self, job: str, started: float, status: str, items: int, new: int, changed: int, message: str = "") -> None:
        self.conn.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (job, started, time.time(), status, items, new, changed, message[:500]),
        )
        self.conn.commit()

    def last_runs(self, limit: int = 10):
        return self.conn.execute(
            "SELECT job, started, status, items, new, changed, message FROM runs ORDER BY started DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def close(self) -> None:
        self.conn.close()
