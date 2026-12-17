"""Tiny SQLite layer (thread-safe enough for one worker + the web server)."""
import json
import sqlite3
import threading
import time
from typing import Any

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at REAL, finished_at REAL,
  trigger TEXT, status TEXT, stage TEXT, progress REAL DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER, created_at REAL, updated_at REAL,
  title TEXT, description TEXT, tags TEXT, concept TEXT,
  engine TEXT, status TEXT, stage TEXT, progress REAL DEFAULT 0,
  file_path TEXT, youtube_id TEXT, error TEXT, format TEXT DEFAULT 'short'
);
CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL, run_id INTEGER, video_id INTEGER, level TEXT, msg TEXT
);
CREATE TABLE IF NOT EXISTS trends (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER, source TEXT, title TEXT, url TEXT,
  views INTEGER, velocity REAL, tags TEXT
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    with _lock, _conn() as c:
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(videos)")}
        if "format" not in cols:  # migration: long-form support
            c.execute("ALTER TABLE videos ADD COLUMN format TEXT DEFAULT 'short'")
        # A crash/restart mid-run leaves rows "running": mark them failed.
        c.execute("UPDATE runs SET status='failed', error='interrupted (server restart)' "
                  "WHERE status='running'")
        c.execute("UPDATE videos SET status='failed', error='interrupted (server restart)' "
                  "WHERE status IN ('generating','assembling','uploading','queued')")


def execute(sql: str, params: tuple = ()) -> int:
    with _lock, _conn() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


def query(sql: str, params: tuple = ()) -> list[dict]:
    with _lock, _conn() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def one(sql: str, params: tuple = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def update(table: str, row_id: int, **fields: Any) -> None:
    if table == "videos":
        fields["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {cols} WHERE id=?", (*fields.values(), row_id))


def log(msg: str, run_id: int | None = None, video_id: int | None = None, level: str = "info") -> None:
    execute("INSERT INTO logs (ts, run_id, video_id, level, msg) VALUES (?,?,?,?,?)",
            (time.time(), run_id, video_id, level, msg))
    print(f"[{level}] run={run_id} video={video_id} {msg}", flush=True)


def kv_get(key: str, default: Any = None) -> Any:
    row = one("SELECT value FROM kv WHERE key=?", (key,))
    return json.loads(row["value"]) if row else default


def kv_set(key: str, value: Any) -> None:
    execute("INSERT INTO kv (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))


def get_settings() -> dict:
    s = dict(config.DEFAULT_SETTINGS)
    s.update(kv_get("settings", {}))
    return s
