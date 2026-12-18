"""Tiny durable store: SQLite, JSON blobs, one lock. Survives restarts; that is all it needs to do."""
from __future__ import annotations
import json, os, sqlite3, threading, time

DB = os.environ.get("SF_DB", "sf.db")
_lock = threading.Lock()
_conn = sqlite3.connect(DB, check_same_thread=False, isolation_level=None)
_conn.execute("PRAGMA journal_mode=WAL")
_conn.execute("CREATE TABLE IF NOT EXISTS kv (kind TEXT, id TEXT, json TEXT, updated REAL, PRIMARY KEY(kind,id))")
_conn.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, monitor_id TEXT, ts REAL, kind TEXT, json TEXT)")


def put(kind: str, id: str, obj: dict) -> None:
    with _lock:
        _conn.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?,?)", (kind, id, json.dumps(obj), time.time()))


def get(kind: str, id: str) -> dict | None:
    with _lock:
        row = _conn.execute("SELECT json FROM kv WHERE kind=? AND id=?", (kind, id)).fetchone()
    return json.loads(row[0]) if row else None


def all(kind: str) -> list[dict]:
    with _lock:
        rows = _conn.execute("SELECT json FROM kv WHERE kind=? ORDER BY updated DESC", (kind,)).fetchall()
    return [json.loads(r[0]) for r in rows]


def add_event(monitor_id: str, kind: str, data: dict) -> int:
    with _lock:
        cur = _conn.execute("INSERT INTO events (monitor_id, ts, kind, json) VALUES (?,?,?,?)",
                            (monitor_id, time.time(), kind, json.dumps(data)))
        return cur.lastrowid


def events(monitor_id: str, limit: int = 100) -> list[dict]:
    with _lock:
        rows = _conn.execute("SELECT seq, ts, kind, json FROM events WHERE monitor_id=? ORDER BY seq DESC LIMIT ?",
                             (monitor_id, limit)).fetchall()
    return [{"seq": s, "ts": ts, "kind": k, **json.loads(j)} for s, ts, k, j in rows]
