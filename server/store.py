"""SQLite persistence for the console state (demo).

A single-row JSON document is enough for the current simulation: account,
positions, orders, strategies, alerts and audit are saved atomically after each
write operation. Production would use normalized tables + append-only audit.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ROOT


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StateStore:
    def __init__(self, path: str | Path | None = None) -> None:
        configured = path or os.environ.get("QT_DB_PATH")
        self.path = Path(configured) if configured else ROOT / "data" / "qt_console.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.path), timeout=10)

    def _init_db(self) -> None:
        with self.lock, self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS state ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), "
                "payload TEXT NOT NULL, "
                "updated_at TEXT NOT NULL)"
            )

    def save(self, payload: dict[str, Any]) -> None:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        stamp = _now()
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO state (id, payload, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
                (text, stamp),
            )

    def load(self) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT payload FROM state WHERE id = 1").fetchone()
        if not row:
            return None
        try:
            data = json.loads(row[0])
        except (TypeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def clear(self) -> None:
        with self.lock, self._connect() as conn:
            conn.execute("DELETE FROM state WHERE id = 1")

    def stats(self) -> dict[str, Any]:
        updated_at = None
        persisted = False
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT updated_at FROM state WHERE id = 1").fetchone()
            if row:
                persisted = True
                updated_at = row[0]
        size = self.path.stat().st_size if self.path.exists() else 0
        return {
            "mode": "sqlite",
            "path": str(self.path),
            "exists": self.path.exists(),
            "persisted": persisted,
            "size_bytes": size,
            "updated_at": updated_at,
        }
