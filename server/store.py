"""SQLite persistence for the console state and append-only audit.

- ``state``: single-row JSON document for fast restore of the simulated account.
- ``audit_events``: append-only audit rows with request context (actor / IP /
  request id / before / after) and an HMAC-SHA256 hash chain.
- ``audit_meta``: holds the per-install audit signing key. ``QT_AUDIT_KEY`` is
  used on first initialization; afterwards the stored key is authoritative so
  the chain survives restarts.

The hash chain makes silent edits detectable: each row's hash covers the
previous row's hash plus all mutable fields. ``verify_audit`` walks the chain
and reports the first broken link. This is tamper-evident, not a replacement
for WORM storage or external notarization.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ROOT

GENESIS_HASH = "0" * 64

AUDIT_COLUMNS = (
    "id",
    "ts",
    "actor",
    "ip",
    "action",
    "entity",
    "detail",
    "request_id",
    "before",
    "after",
    "seq",
    "prev_hash",
    "hash",
)

SELECT_AUDIT = (
    "SELECT id, ts, actor, ip, action, entity, detail, request_id, "
    '"before", "after", seq, prev_hash, hash FROM audit_events'
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dump(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load(value: str | None) -> Any:
    if value in (None, ""):
        return None
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return value


def _canonical(
    *,
    seq: int,
    entry: dict[str, Any],
    before_text: str | None,
    after_text: str | None,
    prev_hash: str,
) -> str:
    payload = {
        "seq": seq,
        "id": entry.get("id"),
        "ts": entry.get("ts"),
        "actor": entry.get("actor"),
        "ip": entry.get("ip"),
        "action": entry.get("action"),
        "entity": entry.get("entity"),
        "detail": entry.get("detail"),
        "request_id": entry.get("request_id"),
        "before": before_text,
        "after": after_text,
        "prev_hash": prev_hash,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sign(canonical: str, key: str) -> str:
    return hmac.new(key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def _row_to_audit(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": row[0],
        "ts": row[1],
        "actor": row[2],
        "ip": row[3],
        "action": row[4],
        "entity": row[5],
        "detail": row[6],
        "request_id": row[7],
        "before": _load(row[8]),
        "after": _load(row[9]),
        "seq": row[10],
        "prev_hash": row[11],
        "hash": row[12],
    }


class StateStore:
    def __init__(self, path: str | Path | None = None) -> None:
        configured = path or os.environ.get("QT_DB_PATH")
        self.path = Path(configured) if configured else ROOT / "data" / "qt_console.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._key_source = "store"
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
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit_meta ("
                "key TEXT PRIMARY KEY, "
                "value TEXT NOT NULL)"
            )
            existing = {row[1] for row in conn.execute("PRAGMA table_info(audit_events)")}
            for column, ddl in (
                ("ip", "TEXT"),
                ("before", "TEXT"),
                ("after", "TEXT"),
                ("seq", "INTEGER"),
                ("prev_hash", "TEXT"),
                ("hash", "TEXT"),
            ):
                if column not in existing:
                    conn.execute(f'ALTER TABLE audit_events ADD COLUMN "{column}" {ddl}')
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_events(ts DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_events(action)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_seq ON audit_events(seq)")
            self._audit_key(conn)
        self._backfill_chain()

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

    # ------------------------------------------------------------- audit key
    def _audit_key(self, conn: sqlite3.Connection) -> str:
        row = conn.execute("SELECT value FROM audit_meta WHERE key = 'audit_key'").fetchone()
        if row:
            return str(row[0])
        env_key = os.environ.get("QT_AUDIT_KEY")
        key = env_key or secrets.token_hex(32)
        conn.execute(
            "INSERT OR REPLACE INTO audit_meta (key, value) VALUES ('audit_key', ?)",
            (key,),
        )
        self._key_source = "env" if env_key else "generated"
        return key

    def _backfill_chain(self) -> None:
        """Chain audit rows created before hash-chain support existed."""
        with self.lock, self._connect() as conn:
            pending = conn.execute(
                "SELECT id, ts, actor, ip, action, entity, detail, request_id, "
                '"before", "after" FROM audit_events WHERE hash IS NULL '
                "ORDER BY ts ASC, rowid ASC"
            ).fetchall()
            if not pending:
                return
            key = self._audit_key(conn)
            last = conn.execute(
                "SELECT seq, hash FROM audit_events WHERE hash IS NOT NULL "
                "ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            seq = int(last[0]) if last and last[0] is not None else 0
            prev_hash = str(last[1]) if last else GENESIS_HASH
            for row in pending:
                seq += 1
                entry = {
                    "id": row[0],
                    "ts": row[1],
                    "actor": row[2],
                    "ip": row[3],
                    "action": row[4],
                    "entity": row[5],
                    "detail": row[6],
                    "request_id": row[7],
                }
                before_text, after_text = row[8], row[9]
                canonical = _canonical(
                    seq=seq,
                    entry=entry,
                    before_text=before_text,
                    after_text=after_text,
                    prev_hash=prev_hash,
                )
                digest = _sign(canonical, key)
                conn.execute(
                    "UPDATE audit_events SET seq = ?, prev_hash = ?, hash = ? WHERE id = ?",
                    (seq, prev_hash, digest, entry["id"]),
                )
                prev_hash = digest

    # ------------------------------------------------------------- audit write
    def append_audit(self, entry: dict[str, Any]) -> dict[str, Any]:
        before_text = _dump(entry.get("before"))
        after_text = _dump(entry.get("after"))
        with self.lock, self._connect() as conn:
            key = self._audit_key(conn)
            last = conn.execute(
                "SELECT seq, hash FROM audit_events WHERE hash IS NOT NULL "
                "ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            seq = int(last[0]) + 1 if last and last[0] is not None else 1
            prev_hash = str(last[1]) if last else GENESIS_HASH
            canonical = _canonical(
                seq=seq,
                entry=entry,
                before_text=before_text,
                after_text=after_text,
                prev_hash=prev_hash,
            )
            digest = _sign(canonical, key)
            cursor = conn.execute(
                "INSERT OR IGNORE INTO audit_events "
                "(id, ts, actor, ip, action, entity, detail, request_id, "
                '"before", "after", seq, prev_hash, hash) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.get("id"),
                    entry.get("ts"),
                    entry.get("actor"),
                    entry.get("ip"),
                    entry.get("action"),
                    entry.get("entity"),
                    entry.get("detail"),
                    entry.get("request_id"),
                    before_text,
                    after_text,
                    seq,
                    prev_hash,
                    digest,
                ),
            )
            if cursor.rowcount == 0:
                row = conn.execute(SELECT_AUDIT + " WHERE id = ?", (entry.get("id"),)).fetchone()
                return _row_to_audit(row) if row else dict(entry)
        enriched = dict(entry)
        enriched.update(
            {
                "before": entry.get("before"),
                "after": entry.get("after"),
                "seq": seq,
                "prev_hash": prev_hash,
                "hash": digest,
            }
        )
        return enriched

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
            where.append(
                "(id LIKE ? OR actor LIKE ? OR ip LIKE ? OR action LIKE ? "
                "OR entity LIKE ? OR detail LIKE ? OR request_id LIKE ?)"
            )
            params.extend([like] * 7)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM audit_events" + clause, params).fetchone()[0]
            rows = conn.execute(
                SELECT_AUDIT + clause + " ORDER BY ts DESC, rowid DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        items = [_row_to_audit(row) for row in rows]
        return {
            "items": items,
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "filters": {"action": action or "all", "q": q or ""},
        }

    def audit_detail(self, audit_id: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            row = conn.execute(SELECT_AUDIT + " WHERE id = ?", (audit_id,)).fetchone()
        return _row_to_audit(row) if row else None

    def replay_audit(
        self,
        entity: str | None = None,
        action: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Return matching events in chain order for entity/action replay."""
        limit = max(1, min(int(limit), 1000))
        where: list[str] = []
        params: list[Any] = []
        if entity:
            where.append("entity = ?")
            params.append(entity)
        if action and action != "all":
            where.append("action LIKE ?")
            params.append(action + "%")
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                SELECT_AUDIT + clause + " ORDER BY seq ASC LIMIT ?",
                params + [limit],
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM audit_events" + clause, params).fetchone()[0]
        return {
            "entity": entity,
            "action": action or "all",
            "total": int(total),
            "items": [_row_to_audit(row) for row in rows],
        }

    def verify_audit(self) -> dict[str, Any]:
        """Walk the HMAC chain and report the first broken link."""
        with self.lock, self._connect() as conn:
            key = self._audit_key(conn)
            rows = conn.execute(
                "SELECT id, ts, actor, ip, action, entity, detail, request_id, "
                '"before", "after", seq, prev_hash, hash FROM audit_events '
                "WHERE seq IS NOT NULL ORDER BY seq ASC"
            ).fetchall()
        prev_hash = GENESIS_HASH
        prev_seq = 0
        checked = 0
        for row in rows:
            entry = _row_to_audit(row)
            expected_seq = checked + 1
            if int(entry["seq"] or 0) != expected_seq:
                return {
                    "ok": False,
                    "checked": checked,
                    "total": len(rows),
                    "broken_at": entry["id"],
                    "reason": f"sequence gap: expected {expected_seq}, got {entry['seq']}",
                    "head_seq": prev_seq,
                    "head_hash": prev_hash,
                    "key_source": self._key_source,
                }
            if entry["prev_hash"] != prev_hash:
                return {
                    "ok": False,
                    "checked": checked,
                    "total": len(rows),
                    "broken_at": entry["id"],
                    "reason": "previous hash mismatch",
                    "head_seq": prev_seq,
                    "head_hash": prev_hash,
                    "key_source": self._key_source,
                }
            canonical = _canonical(
                seq=int(entry["seq"]),
                entry=entry,
                before_text=_dump(entry["before"]),
                after_text=_dump(entry["after"]),
                prev_hash=entry["prev_hash"],
            )
            if _sign(canonical, key) != entry["hash"]:
                return {
                    "ok": False,
                    "checked": checked,
                    "total": len(rows),
                    "broken_at": entry["id"],
                    "reason": "hash mismatch",
                    "head_seq": prev_seq,
                    "head_hash": prev_hash,
                    "key_source": self._key_source,
                }
            prev_hash = entry["hash"]
            prev_seq = entry["seq"]
            checked += 1
        return {
            "ok": True,
            "checked": checked,
            "total": len(rows),
            "broken_at": None,
            "reason": None,
            "head_seq": prev_seq if checked else 0,
            "head_hash": prev_hash,
            "key_source": self._key_source,
        }

    def export_audit(
        self,
        action: str | None = None,
        q: str | None = None,
        limit: int = 5000,
    ) -> str:
        """Export matching audit rows as CSV (newest first, hash included)."""
        limit = max(1, min(int(limit), 10000))
        where: list[str] = []
        params: list[Any] = []
        if action and action != "all":
            where.append("action LIKE ?")
            params.append(action + "%")
        if q:
            like = f"%{q}%"
            where.append(
                "(id LIKE ? OR actor LIKE ? OR ip LIKE ? OR action LIKE ? "
                "OR entity LIKE ? OR detail LIKE ? OR request_id LIKE ?)"
            )
            params.extend([like] * 7)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                SELECT_AUDIT + clause + " ORDER BY ts DESC, rowid DESC LIMIT ?",
                params + [limit],
            ).fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "seq",
                "id",
                "ts",
                "actor",
                "ip",
                "action",
                "entity",
                "detail",
                "request_id",
                "before",
                "after",
                "prev_hash",
                "hash",
            ]
        )
        for row in rows:
            item = _row_to_audit(row)
            writer.writerow(
                [
                    item["seq"],
                    item["id"],
                    item["ts"],
                    item["actor"],
                    item["ip"],
                    item["action"],
                    item["entity"],
                    item["detail"],
                    item["request_id"],
                    _dump(item["before"]) or "",
                    _dump(item["after"]) or "",
                    item["prev_hash"],
                    item["hash"],
                ]
            )
        return buffer.getvalue()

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
            head = conn.execute(
                "SELECT seq, hash FROM audit_events WHERE hash IS NOT NULL "
                "ORDER BY seq DESC LIMIT 1"
            ).fetchone()
        size = self.path.stat().st_size if self.path.exists() else 0
        return {
            "mode": "sqlite",
            "path": str(self.path),
            "exists": self.path.exists(),
            "persisted": persisted,
            "size_bytes": size,
            "updated_at": updated_at,
            "audit_events": audit_events,
            "audit_head_seq": int(head[0]) if head and head[0] is not None else 0,
            "audit_head_hash": head[1] if head else GENESIS_HASH,
            "audit_key_source": self._key_source,
        }
