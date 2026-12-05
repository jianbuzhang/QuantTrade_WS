"""SQLite persistence for the console state and append-only audit (demo).

- `state`: single-row JSON document for fast restore of the simulated account.
- `audit_events`: append-only audit rows, queryable with filters and pagination.

Production would use normalized trading tables, migrations, backups and an
immutable audit pipeline; this module is intentionally small for the demo.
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
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit_events ("
                "id TEXT PRIMARY KEY, "
                "ts TEXT NOT NULL, "
                "actor TEXT, "
                "action TEXT, "
                "entity TEXT, "
                "detail TEXT, "
                "request_id TEXT)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_events(ts DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_events(action)")

    # ------------------------------------------------------------- state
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
            conn.execute("DELETE FROM audit_events")

    # ------------------------------------------------------------- audit
    def append_audit(self, entry: dict[str, Any]) -> None:
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO audit_events (id, ts, actor, action, entity, detail, request_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.get("id"),
                    entry.get("ts"),
                    entry.get("actor"),
                    entry.get("action"),
                    entry.get("entity"),
                    entry.get("detail"),
                    entry.get("request_id"),
                ),
            )

    def audit_count(self) -> int:
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()
        return int(row[0]) if row else 0

    def query_audit(
        self,
        limit: int = 25,
        offset: int = 0,
        action: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        where: list[str] = []
        params: list[Any] = []
        if action and action != "all":
            where.append("action LIKE ?")
            params.append(action + "%")
        if q:
            like = f"%{q}%"
            where.append("(id LIKE ? OR actor LIKE ? OR action LIKE ? OR entity LIKE ? OR detail LIKE ?)")
            params.extend([like, like, like, like, like])
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM audit_events" + clause, params).fetchone()[0]
            rows = conn.execute(
                "SELECT id, ts, actor, action, entity, detail, request_id FROM audit_events"
                + clause
                + " ORDER BY ts DESC, rowid DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        items = [
            {
                "id": row[0],
                "ts": row[1],
                "actor": row[2],
                "action": row[3],
                "entity": row[4],
                "detail": row[5],
                "request_id": row[6],
            }
            for row in rows
        ]
        return {
            "items": items,
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "filters": {"action": action or "all", "q": q or ""},
        }

    # ------------------------------------------------------------- stats
    def stats(self) -> dict[str, Any]:
        updated_at = None
        persisted = False
        with self.lock, self._connect() as conn:
            row = conn.execute("SELECT updated_at FROM state WHERE id = 1").fetchone()
            if row:
                persisted = True
                updated_at = row[0]
            audit_row = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()
            audit_events = int(audit_row[0]) if audit_row else 0
        size = self.path.stat().st_size if self.path.exists() else 0
        return {
            "mode": "sqlite",
            "path": str(self.path),
            "exists": self.path.exists(),
            "persisted": persisted,
            "size_bytes": size,
            "updated_at": updated_at,
            "audit_events": audit_events,
        }
