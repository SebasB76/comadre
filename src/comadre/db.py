"""Comadre's database: one SQLite file in the data folder.

Every change also lands in `log`, which triggers keep append-only: a correction is a new row, never an edit, so the
assembly can always see who recorded what and when.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from comadre.config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS families (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT UNIQUE, roles TEXT NOT NULL,
    family_id INTEGER REFERENCES families(id), active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS children (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, family_id INTEGER NOT NULL REFERENCES families(id),
    notes TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS pickups (
    id INTEGER PRIMARY KEY, child_id INTEGER NOT NULL REFERENCES children(id), name TEXT NOT NULL,
    relation TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY, day TEXT NOT NULL, task TEXT NOT NULL, person_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'scheduled', original_id INTEGER REFERENCES people(id), updated_at TEXT NOT NULL,
    UNIQUE (day, task));
CREATE TABLE IF NOT EXISTS lunches (
    day TEXT NOT NULL, family_id INTEGER NOT NULL REFERENCES families(id), portions INTEGER NOT NULL,
    PRIMARY KEY (day, family_id));
CREATE TABLE IF NOT EXISTS contributions (
    id INTEGER PRIMARY KEY, day TEXT NOT NULL, family_id INTEGER NOT NULL REFERENCES families(id),
    kind TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', amount REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS gas (id INTEGER PRIMARY KEY, day TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workdays (
    day TEXT NOT NULL, person_id INTEGER NOT NULL REFERENCES people(id), PRIMARY KEY (day, person_id));
CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY, child_id INTEGER NOT NULL REFERENCES children(id), day TEXT NOT NULL,
    arrived TEXT NOT NULL, left_at TEXT, picked_by TEXT, authorized INTEGER, UNIQUE (child_id, day));
CREATE TABLE IF NOT EXISTS child_notes (
    id INTEGER PRIMARY KEY, child_id INTEGER NOT NULL REFERENCES children(id), at TEXT NOT NULL, text TEXT NOT NULL,
    by_id INTEGER REFERENCES people(id));
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES people(id), crop TEXT NOT NULL,
    quintales REAL NOT NULL, weigher TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, receipt TEXT NOT NULL DEFAULT 'sent');
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY, seller_id INTEGER NOT NULL REFERENCES people(id), crop TEXT NOT NULL,
    quintales REAL NOT NULL, price REAL NOT NULL, buyer TEXT NOT NULL DEFAULT '', at TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '', below_floor INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sale_parts (
    id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id),
    delivery_id INTEGER NOT NULL REFERENCES deliveries(id), owner_id INTEGER NOT NULL REFERENCES people(id),
    quintales REAL NOT NULL, amount REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending', answered_at TEXT);
CREATE TABLE IF NOT EXISTS agreements (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL, owner_id INTEGER REFERENCES people(id), due TEXT,
    status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, closed_at TEXT);
CREATE TABLE IF NOT EXISTS survey (
    id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES people(id), period TEXT NOT NULL,
    question TEXT NOT NULL, hours REAL NOT NULL, at TEXT NOT NULL, UNIQUE (person_id, period, question));
CREATE TABLE IF NOT EXISTS day_clock (
    person_id INTEGER NOT NULL REFERENCES people(id), period TEXT NOT NULL, hours TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (person_id, period));
CREATE TABLE IF NOT EXISTS child_photos (
    child_id INTEGER PRIMARY KEY REFERENCES children(id), consent TEXT NOT NULL DEFAULT 'asked',
    mother_id INTEGER REFERENCES people(id), answered_at TEXT, photo TEXT, photo_at TEXT);
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref_id INTEGER NOT NULL, path TEXT NOT NULL, at TEXT NOT NULL,
    by_id INTEGER REFERENCES people(id));
CREATE TABLE IF NOT EXISTS polls (
    id TEXT PRIMARY KEY, chat TEXT NOT NULL, kind TEXT NOT NULL, voters TEXT NOT NULL, options TEXT NOT NULL,
    multi INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, starts_at TEXT NOT NULL, place TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES people(id), created_at TEXT NOT NULL, cancelled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS finds (
    url TEXT PRIMARY KEY, title TEXT NOT NULL, when_on TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '',
    why TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', found_at TEXT NOT NULL,
    kept INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS fired (job TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (job, key));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, chat TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor_id INTEGER, action TEXT NOT NULL, details TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS log_no_update BEFORE UPDATE ON log BEGIN SELECT RAISE(ABORT, 'log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS log_no_delete BEFORE DELETE ON log BEGIN SELECT RAISE(ABORT, 'log is append-only'); END;
"""


def db_path() -> Path:
    return data_dir() / "comadre.db"


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def all(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def run(self, sql: str, *args) -> int:
        """Runs a write; returns the new row's id for an INSERT."""
        return self.conn.execute(sql, args).lastrowid or 0

    def log(self, at: datetime, actor_id: int | None, action: str, **details) -> None:
        self.run("INSERT INTO log (at, actor_id, action, details) VALUES (?, ?, ?, ?)",
                 at.isoformat(timespec="seconds"), actor_id, action, json.dumps(details, ensure_ascii=False))

    def setting(self, key: str, default: str = "") -> str:
        row = self.one("SELECT value FROM settings WHERE key = ?", key)
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.run("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 key, value)

    def fire_once(self, job: str, key: str, at: datetime) -> bool:
        """True the first time (job, key) is seen: a scheduled job runs once per slot even if the clock repeats."""
        try:
            self.run("INSERT INTO fired (job, key, at) VALUES (?, ?, ?)", job, key, at.isoformat(timespec="seconds"))
            return True
        except sqlite3.IntegrityError:
            return False
