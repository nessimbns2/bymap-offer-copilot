"""Audit record in SQLite: what was generated, what the shop owner approved, and when."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

# relative paths are resolved from the project folder, not from wherever the server was started
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# shortcut: on Vercel only /tmp is writable and it is wiped between cold starts, so the demo's history
# is temporary there; a hosted database (Postgres) is the upgrade for real use.
DB_PATH = os.getenv("DB_PATH", "/tmp/copilot.db" if os.getenv("VERCEL") else "data/copilot.db")
if DB_PATH != ":memory:" and not os.path.isabs(DB_PATH):
    DB_PATH = os.path.join(_ROOT, DB_PATH)


@contextmanager
def _conn():
    """Commit on success, always close (sqlite3's own `with` only commits; an open file stays locked on Windows)."""
    if DB_PATH != ":memory:":
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        shop TEXT NOT NULL,
        input_text TEXT NOT NULL,
        generated TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'draft',  -- draft -> approved (published) ; nothing is public before
        approved TEXT,
        approved_at TEXT)""")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_draft(shop: dict, text: str, generated: dict) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO records (created_at, shop, input_text, generated) VALUES (?,?,?,?)",
                        (_now(), json.dumps(shop, ensure_ascii=False), text, json.dumps(generated, ensure_ascii=False)))
        return cur.lastrowid


def get(record_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    for k in ("shop", "generated", "approved"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d


def approve(record_id: int, approved: dict) -> None:
    # Generated version is never overwritten: both stay side by side for the audit.
    with _conn() as c:
        c.execute("UPDATE records SET status='approved', approved=?, approved_at=? WHERE id=? AND status='draft'",
                  (json.dumps(approved, ensure_ascii=False, default=str), _now(), record_id))


def list_records(limit: int = 50) -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT id, created_at, shop, input_text, status, approved_at FROM records "
                         "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) | {"shop": json.loads(r["shop"])} for r in rows]
