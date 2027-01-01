"""SQLite storage: proposals, runs, small state values and the audit log.

One file on one host is enough here: a single guard process writes it, and a backup is one
file copy. Every method is a short transaction.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (          -- everything that waits for a person
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                     -- reminder | escalation
    status TEXT NOT NULL,                   -- see service.py
    customer TEXT NOT NULL,                 -- pseudonym
    partner_id INTEGER NOT NULL,
    reason TEXT NOT NULL,                   -- the agent's explanation
    tone TEXT, body TEXT,
    invoices TEXT NOT NULL,                 -- JSON snapshot: what the person approves
    run_id INTEGER,
    created_at TEXT NOT NULL,
    decided_by TEXT, decided_at TEXT, note TEXT, message_id INTEGER
);
-- At most one open item per customer, even if two runs overlap.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_item ON items (partner_id)
    WHERE status IN ('pending', 'sending');
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    trigger TEXT NOT NULL,                  -- schedule | interval | manual
    status TEXT NOT NULL,                   -- running | completed | failed | interrupted
    started_at TEXT NOT NULL, finished_at TEXT,
    model TEXT, steps INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0, summary TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS model_calls (    -- one row per request, never its content
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL, at TEXT NOT NULL,
    url TEXT NOT NULL, model TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL,
    seconds REAL NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
    hash TEXT NOT NULL                      -- covers this row and the hash of the previous one
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
    BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
    BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

Row = dict[str, Any]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Opened at start-up, afterwards used only by the event loop's thread (see web.py).
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def rows(self, sql: str, *args: Any) -> list[Row]:
        return [dict(row) for row in self._db.execute(sql, args)]

    def one(self, sql: str, *args: Any) -> Row | None:
        row = self._db.execute(sql, args).fetchone()
        return dict(row) if row else None

    # Table and column names below only ever come from this code base, never from a request.
    def insert(self, table: str, **values: Any) -> int:
        columns, marks = ", ".join(values), ", ".join("?" * len(values))
        cursor = self._db.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
            tuple(values.values()),
        )
        return int(cursor.lastrowid or 0)

    def update(self, table: str, row_id: int, *, expect: str | None = None, **values: Any) -> bool:
        """Change one row. With ``expect`` it only succeeds from that status, atomically."""
        assignments = ", ".join(f"{column} = ?" for column in values)
        sql = f"UPDATE {table} SET {assignments} WHERE id = ?"  # noqa: S608
        args = [*values.values(), row_id]
        if expect is not None:
            sql, args = sql + " AND status = ?", [*args, expect]
        return self._db.execute(sql, args).rowcount == 1

    def reset_items(self) -> None:
        """Demo only: nobody waits any more, so the next run starts from the beginning."""
        self._db.execute("UPDATE items SET status = 'reset' WHERE status != 'sending'")

    # --- State values -------------------------------------------------------------------

    def get(self, key: str) -> str | None:
        row = self.one("SELECT value FROM state WHERE key = ?", key)
        return row["value"] if row else None

    def set(self, key: str, value: str | None) -> None:
        if value is None:
            self._db.execute("DELETE FROM state WHERE key = ?", (key,))
        else:
            self._db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, value))

    # --- Audit log ----------------------------------------------------------------------

    def audit(self, actor: str, action: str, **detail: Any) -> None:
        text, at = json.dumps(detail, ensure_ascii=False, sort_keys=True), now()
        self._db.execute("BEGIN IMMEDIATE")  # two writers must not chain onto the same row
        try:
            last = self.one("SELECT hash FROM audit ORDER BY id DESC LIMIT 1")
            digest = _digest(last["hash"] if last else "", at, actor, action, text)
            self.insert("audit", at=at, actor=actor, action=action, detail=text, hash=digest)
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    def first_broken_audit_row(self) -> int | None:
        """Recalculate the chain. Returns the first row that was altered, or None."""
        previous = ""
        for row in self._db.execute("SELECT * FROM audit ORDER BY id"):
            previous = _digest(previous, row["at"], row["actor"], row["action"], row["detail"])
            if previous != row["hash"]:
                return int(row["id"])
        return None

    # --- Backup -------------------------------------------------------------------------

    def backup(self, target: Path, keep: int) -> None:
        """Consistent copy while the guard keeps running, then drop the oldest copies."""
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(".partial")
        with closing(sqlite3.connect(partial)) as copy:
            self._db.backup(copy)
        partial.replace(target)
        for old in sorted(target.parent.glob("*.db"))[:-keep]:
            old.unlink()


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
