"""SQLite-backed repository with exclusive write transactions."""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from teatender_v2.db.repository import Repository

_MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "001_domains_a_e.sql"
_write_lock = threading.RLock()


class SqliteRepository(Repository):
    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._apply_migrations()

    def _apply_migrations(self) -> None:
        sql = _MIGRATION.read_text(encoding="utf-8")
        with _write_lock:
            self._conn.executescript(sql)

    def execute(self, sql: str, params: tuple | list = ()) -> Any:
        with _write_lock:
            cur = self._conn.execute(sql, params)
            return cur

    def fetchone(self, sql: str, params: tuple | list = ()) -> Optional[dict]:
        cur = self._conn.execute(sql, params)
        row = cur.fetchone()
        return dict(row) if row else None

    def fetchall(self, sql: str, params: tuple | list = ()) -> list[dict]:
        cur = self._conn.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def with_transaction(self, fn: Callable[["SqliteRepository"], Any]) -> Any:
        with _write_lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(self)
                self._conn.execute("COMMIT")
                return result
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def close(self) -> None:
        with _write_lock:
            self._conn.close()


def open_memory_repo() -> SqliteRepository:
    """In-memory DB for tests (shared cache name for multi-connection not needed)."""
    return SqliteRepository(":memory:")
