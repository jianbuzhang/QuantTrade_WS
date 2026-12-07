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
from datetime import UTC, datetime, timedelta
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
    return datetime.now(UTC).isoformat(timespec="seconds")


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((pct / 100) * (len(ordered) - 1)))))
    return float(ordered[index])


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


def _row_to_approval(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": row[0],
        "action": row[1],
        "reason": row[2],
        "payload": _load(row[3]),
        "requested_by": row[4],
        "requested_at": row[5],
        "expires_at": row[6],
        "status": row[7],
        "decided_by": row[8],
        "decided_at": row[9],
        "executed_at": row[10],
        "result": _load(row[11]),
        "audit_id": row[12],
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
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_meta ("
                "key TEXT PRIMARY KEY, "
                "value TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', '2')"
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
            conn.execute(
                "CREATE TABLE IF NOT EXISTS trade_orders ("
                "id TEXT PRIMARY KEY, "
                "client_order_id TEXT UNIQUE, "
                "symbol TEXT NOT NULL, "
                "side TEXT NOT NULL, "
                "qty REAL NOT NULL, "
                "type TEXT NOT NULL, "
                "price REAL, "
                "sl REAL, "
                "tp REAL, "
                "status TEXT NOT NULL, "
                "source TEXT, "
                "strategy TEXT, "
                "reason TEXT, "
                "created_at TEXT, "
                "filled_at TEXT, "
                "updated_at TEXT, "
                "audit_id TEXT, "
                "filled_qty REAL DEFAULT 0, "
                "avg_fill_price REAL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS order_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "order_id TEXT NOT NULL, "
                "from_status TEXT, "
                "to_status TEXT, "
                "ts TEXT NOT NULL, "
                "detail TEXT, "
                "audit_id TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS trade_fills ("
                "id TEXT PRIMARY KEY, "
                "order_id TEXT, "
                "position_id TEXT, "
                "symbol TEXT, "
                "side TEXT, "
                "qty REAL, "
                "price REAL, "
                "kind TEXT, "
                "realized REAL, "
                "slippage REAL, "
                "latency_ms REAL, "
                "ts TEXT, "
                "audit_id TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS approval_requests ("
                "id TEXT PRIMARY KEY, "
                "action TEXT NOT NULL, "
                "reason TEXT, "
                "payload TEXT, "
                "requested_by TEXT NOT NULL, "
                "requested_at TEXT NOT NULL, "
                "expires_at TEXT NOT NULL, "
                "status TEXT NOT NULL, "
                "decided_by TEXT, "
                "decided_at TEXT, "
                "executed_at TEXT, "
                "result TEXT, "
                "audit_id TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS trade_positions ("
                "id TEXT PRIMARY KEY, "
                "order_id TEXT, "
                "symbol TEXT, "
                "side TEXT, "
                "qty REAL, "
                "entry REAL, "
                "sl REAL, "
                "tp REAL, "
                "strategy TEXT, "
                "status TEXT, "
                "opened_at TEXT, "
                "closed_at TEXT, "
                "realized REAL, "
                "updated_at TEXT)"
            )
            order_columns = {row[1] for row in conn.execute("PRAGMA table_info(trade_orders)")}
            if "filled_qty" not in order_columns:
                conn.execute("ALTER TABLE trade_orders ADD COLUMN filled_qty REAL DEFAULT 0")
            if "avg_fill_price" not in order_columns:
                conn.execute("ALTER TABLE trade_orders ADD COLUMN avg_fill_price REAL")
            conn.execute(
                "UPDATE trade_orders SET filled_qty = qty "
                "WHERE status = 'FILLED' AND (filled_qty IS NULL OR filled_qty = 0)"
            )
            conn.execute(
                "UPDATE trade_orders SET avg_fill_price = price "
                "WHERE status = 'FILLED' AND avg_fill_price IS NULL"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON trade_orders(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_symbol ON trade_orders(symbol)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events(order_id)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fills_order ON trade_fills(order_id)")
            fill_columns = {row[1] for row in conn.execute("PRAGMA table_info(trade_fills)")}
            if "slippage" not in fill_columns:
                conn.execute("ALTER TABLE trade_fills ADD COLUMN slippage REAL")
            if "latency_ms" not in fill_columns:
                conn.execute("ALTER TABLE trade_fills ADD COLUMN latency_ms REAL")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fills_ts ON trade_fills(ts DESC)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_positions_status ON trade_positions(status)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS execution_daily ("
                "date TEXT PRIMARY KEY, "
                "orders_submitted INTEGER NOT NULL, "
                "orders_filled INTEGER NOT NULL, "
                "orders_rejected INTEGER NOT NULL, "
                "fills INTEGER NOT NULL, "
                "filled_qty REAL NOT NULL, "
                "avg_slippage_pips REAL NOT NULL, "
                "p50_latency_ms REAL NOT NULL, "
                "p95_latency_ms REAL NOT NULL, "
                "reject_rate_pct REAL NOT NULL, "
                "fill_rate_pct REAL NOT NULL, "
                "alerts INTEGER NOT NULL, "
                "updated_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_approvals_status ON approval_requests(status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_approvals_requested "
                "ON approval_requests(requested_at DESC)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS idempotency_keys ("
                "key TEXT PRIMARY KEY, "
                "payload_hash TEXT NOT NULL, "
                "order_id TEXT, "
                "created_at TEXT NOT NULL, "
                "last_seen_at TEXT NOT NULL, "
                "hits INTEGER NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_idempotency_order ON idempotency_keys(order_id)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS risk_decisions ("
                "id TEXT PRIMARY KEY, "
                "ts TEXT NOT NULL, "
                "actor TEXT, "
                "request_id TEXT, "
                "symbol TEXT, "
                "side TEXT, "
                "qty REAL, "
                "type TEXT, "
                "ok INTEGER NOT NULL, "
                "decision TEXT, "
                "checks TEXT, "
                "input TEXT, "
                "audit_id TEXT)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_risk_decisions_ts ON risk_decisions(ts DESC)"
            )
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

    # ------------------------------------------------------------- trade ledger
    def upsert_order(
        self,
        order: dict[str, Any],
        *,
        event: dict[str, Any] | None = None,
        audit_id: str | None = None,
    ) -> None:
        """Persist an order row and optionally append a state-transition event."""
        now = _now()
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO trade_orders (id, client_order_id, symbol, side, qty, type, price, sl, tp, "
                "status, source, strategy, reason, created_at, filled_at, updated_at, audit_id, "
                "filled_qty, avg_fill_price) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET qty = excluded.qty, price = excluded.price, "
                "sl = excluded.sl, tp = excluded.tp, status = excluded.status, reason = excluded.reason, "
                "filled_at = excluded.filled_at, updated_at = excluded.updated_at, "
                "audit_id = COALESCE(excluded.audit_id, trade_orders.audit_id), "
                "filled_qty = excluded.filled_qty, avg_fill_price = excluded.avg_fill_price",
                (
                    order.get("id"),
                    order.get("client_order_id"),
                    order.get("symbol"),
                    order.get("side"),
                    float(order.get("qty") or 0),
                    order.get("type"),
                    order.get("price"),
                    order.get("sl"),
                    order.get("tp"),
                    order.get("status"),
                    order.get("source"),
                    order.get("strategy"),
                    order.get("reason"),
                    order.get("created_at"),
                    order.get("filled_at"),
                    order.get("updated_at") or now,
                    audit_id,
                    float(
                        order.get(
                            "filled_qty", order.get("qty") if order.get("status") == "FILLED" else 0
                        )
                        or 0
                    ),
                    order.get(
                        "avg_fill_price",
                        order.get("price") if order.get("status") == "FILLED" else None,
                    ),
                ),
            )
            if event:
                conn.execute(
                    "INSERT INTO order_events (order_id, from_status, to_status, ts, detail, audit_id) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        order.get("id"),
                        event.get("from"),
                        event.get("to") or order.get("status"),
                        event.get("ts") or now,
                        event.get("detail"),
                        audit_id or event.get("audit_id"),
                    ),
                )

    def append_fill(self, fill: dict[str, Any]) -> dict[str, Any]:
        row = dict(fill)
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO trade_fills "
                "(id, order_id, position_id, symbol, side, qty, price, kind, realized, "
                "slippage, latency_ms, ts, audit_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row.get("id"),
                    row.get("order_id"),
                    row.get("position_id"),
                    row.get("symbol"),
                    row.get("side"),
                    row.get("qty"),
                    row.get("price"),
                    row.get("kind"),
                    row.get("realized"),
                    row.get("slippage"),
                    row.get("latency_ms"),
                    row.get("ts") or _now(),
                    row.get("audit_id"),
                ),
            )
        return row

    def upsert_position(
        self,
        position: dict[str, Any],
        *,
        status: str | None = None,
        closed_at: str | None = None,
        realized: float | None = None,
        audit_id: str | None = None,
    ) -> None:
        """Upsert an open/closed position ledger row.

        ``audit_id`` is stored on the related fill by callers; the ledger table
        keeps status, remaining quantity and realized PnL for reconciliation.
        """
        now = _now()
        final_status = status or position.get("status") or "OPEN"
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO trade_positions (id, order_id, symbol, side, qty, entry, sl, tp, strategy, "
                "status, opened_at, closed_at, realized, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET qty = excluded.qty, sl = excluded.sl, tp = excluded.tp, "
                "status = excluded.status, closed_at = excluded.closed_at, realized = excluded.realized, "
                "updated_at = excluded.updated_at",
                (
                    position.get("id"),
                    position.get("order_id"),
                    position.get("symbol"),
                    position.get("side"),
                    float(position.get("qty") or 0),
                    position.get("entry"),
                    position.get("sl"),
                    position.get("tp"),
                    position.get("strategy"),
                    final_status,
                    position.get("opened_at"),
                    closed_at if closed_at is not None else position.get("closed_at"),
                    realized if realized is not None else position.get("realized"),
                    now,
                ),
            )

    def sync_ledger(
        self, orders: list[dict[str, Any]], positions: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Backfill normalized tables from the state snapshot when they are empty."""
        counts = self.ledger_counts()
        if counts["orders"] == 0:
            for order in orders:
                self.upsert_order(
                    order,
                    event={"from": None, "to": order.get("status"), "detail": "boot import"},
                )
        if counts["positions"] == 0:
            for position in positions:
                self.upsert_position(position, status="OPEN")
        if counts["fills"] == 0:
            for order in orders:
                if order.get("status") != "FILLED":
                    continue
                self.append_fill(
                    {
                        "id": f"FIL-BACKFILL-{order.get('id')}",
                        "order_id": order.get("id"),
                        "position_id": None,
                        "symbol": order.get("symbol"),
                        "side": order.get("side"),
                        "qty": order.get("qty"),
                        "price": order.get("price"),
                        "kind": "OPEN_BACKFILL",
                        "realized": 0.0,
                        "ts": order.get("filled_at") or order.get("created_at"),
                        "audit_id": None,
                    }
                )
        return self.reconcile_ledger(orders, positions)

    def reset_ledger(self, orders: list[dict[str, Any]], positions: list[dict[str, Any]]) -> None:
        with self.lock, self._connect() as conn:
            conn.execute("DELETE FROM trade_orders")
            conn.execute("DELETE FROM order_events")
            conn.execute("DELETE FROM trade_fills")
            conn.execute("DELETE FROM trade_positions")
        self.sync_ledger(orders, positions)

    def ledger_counts(self) -> dict[str, int]:
        with self.lock, self._connect() as conn:
            orders = conn.execute("SELECT COUNT(*) FROM trade_orders").fetchone()[0]
            fills = conn.execute("SELECT COUNT(*) FROM trade_fills").fetchone()[0]
            positions = conn.execute("SELECT COUNT(*) FROM trade_positions").fetchone()[0]
            events = conn.execute("SELECT COUNT(*) FROM order_events").fetchone()[0]
        return {
            "orders": int(orders),
            "fills": int(fills),
            "positions": int(positions),
            "order_events": int(events),
        }

    def get_idempotency(self, key: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT key, payload_hash, order_id, created_at, last_seen_at, hits "
                "FROM idempotency_keys WHERE key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        return {
            "key": row[0],
            "payload_hash": row[1],
            "order_id": row[2],
            "created_at": row[3],
            "last_seen_at": row[4],
            "hits": int(row[5] or 0),
        }

    def record_idempotency(self, key: str, payload_hash: str, order_id: str) -> dict[str, Any]:
        now = _now()
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO idempotency_keys "
                "(key, payload_hash, order_id, created_at, last_seen_at, hits) "
                "VALUES (?, ?, ?, ?, ?, 0) "
                "ON CONFLICT(key) DO UPDATE SET last_seen_at = excluded.last_seen_at",
                (key, payload_hash, order_id, now, now),
            )
        return self.get_idempotency(key) or {}

    def touch_idempotency(self, key: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            conn.execute(
                "UPDATE idempotency_keys SET hits = hits + 1, last_seen_at = ? WHERE key = ?",
                (_now(), key),
            )
        return self.get_idempotency(key)

    def idempotency_summary(self) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM idempotency_keys").fetchone()[0]
            hits = conn.execute("SELECT COALESCE(SUM(hits), 0) FROM idempotency_keys").fetchone()[0]
            rows = [
                {
                    "key": row[0],
                    "order_id": row[1],
                    "hits": int(row[2] or 0),
                    "created_at": row[3],
                    "last_seen_at": row[4],
                }
                for row in conn.execute(
                    "SELECT key, order_id, hits, created_at, last_seen_at "
                    "FROM idempotency_keys ORDER BY last_seen_at DESC LIMIT 50"
                )
            ]
        return {"total": int(total), "hits": int(hits), "items": rows}

    def purge_idempotency(self, days: int = 7) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        with self.lock, self._connect() as conn:
            result = conn.execute("DELETE FROM idempotency_keys WHERE last_seen_at < ?", (cutoff,))
            removed = result.rowcount
        return int(removed or 0)

    def append_risk_decision(self, entry: dict[str, Any]) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO risk_decisions "
                "(id, ts, actor, request_id, symbol, side, qty, type, ok, decision, checks, input, audit_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.get("id"),
                    entry.get("ts"),
                    entry.get("actor"),
                    entry.get("request_id"),
                    entry.get("symbol"),
                    entry.get("side"),
                    float(entry.get("qty") or 0),
                    entry.get("type"),
                    1 if entry.get("ok") else 0,
                    entry.get("decision"),
                    _dump(entry.get("checks")),
                    _dump(entry.get("input")),
                    entry.get("audit_id"),
                ),
            )
        return entry

    def get_risk_decision(self, decision_id: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, ts, actor, request_id, symbol, side, qty, type, ok, decision, "
                "checks, input, audit_id FROM risk_decisions WHERE id = ?",
                (decision_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "ts": row[1],
            "actor": row[2],
            "request_id": row[3],
            "symbol": row[4],
            "side": row[5],
            "qty": row[6],
            "type": row[7],
            "ok": bool(row[8]),
            "decision": row[9],
            "checks": _load(row[10]) or [],
            "input": _load(row[11]) or {},
            "audit_id": row[12],
        }

    def query_risk_decisions(
        self,
        limit: int = 50,
        offset: int = 0,
        ok: bool | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        where = ""
        params: list[Any] = []
        if ok is not None:
            where = " WHERE ok = ?"
            params.append(1 if ok else 0)
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM risk_decisions" + where, params).fetchone()[
                0
            ]
            rows = conn.execute(
                "SELECT id, ts, actor, request_id, symbol, side, qty, type, ok, decision, "
                "checks, input, audit_id FROM risk_decisions"
                + where
                + " ORDER BY ts DESC, rowid DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        items = [
            {
                "id": row[0],
                "ts": row[1],
                "actor": row[2],
                "request_id": row[3],
                "symbol": row[4],
                "side": row[5],
                "qty": row[6],
                "type": row[7],
                "ok": bool(row[8]),
                "decision": row[9],
                "checks": _load(row[10]) or [],
                "input": _load(row[11]) or {},
                "audit_id": row[12],
            }
            for row in rows
        ]
        return {"items": items, "total": int(total), "limit": limit, "offset": offset}

    def risk_decision_summary(self) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM risk_decisions").fetchone()[0]
            rejected = conn.execute("SELECT COUNT(*) FROM risk_decisions WHERE ok = 0").fetchone()[
                0
            ]
            rows = conn.execute(
                "SELECT id, ts, actor, symbol, side, qty, type, ok, decision "
                "FROM risk_decisions ORDER BY ts DESC, rowid DESC LIMIT 10"
            ).fetchall()
        return {
            "total": int(total),
            "passed": int(total) - int(rejected),
            "rejected": int(rejected),
            "recent": [
                {
                    "id": row[0],
                    "ts": row[1],
                    "actor": row[2],
                    "symbol": row[3],
                    "side": row[4],
                    "qty": row[5],
                    "type": row[6],
                    "ok": bool(row[7]),
                    "decision": row[8],
                }
                for row in rows
            ],
        }

    def ledger_summary(self) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            order_status = {
                row[0]: int(row[1])
                for row in conn.execute("SELECT status, COUNT(*) FROM trade_orders GROUP BY status")
            }
            position_status = {
                row[0]: int(row[1])
                for row in conn.execute(
                    "SELECT status, COUNT(*) FROM trade_positions GROUP BY status"
                )
            }
            fill_kind = {
                row[0]: int(row[1])
                for row in conn.execute("SELECT kind, COUNT(*) FROM trade_fills GROUP BY kind")
            }
            realized_row = conn.execute(
                "SELECT COALESCE(SUM(realized), 0), COALESCE(SUM(qty), 0) FROM trade_fills "
                "WHERE kind IN ('CLOSE', 'PARTIAL_CLOSE')"
            ).fetchone()
        return {
            "orders": {"total": sum(order_status.values()), "by_status": order_status},
            "fills": {
                "total": sum(fill_kind.values()),
                "by_kind": fill_kind,
                "realized": _round(realized_row[0] if realized_row else 0),
                "closed_qty": _round(realized_row[1] if realized_row else 0, 4),
            },
            "positions": {
                "total": sum(position_status.values()),
                "open": position_status.get("OPEN", 0),
                "closed": position_status.get("CLOSED", 0),
                "by_status": position_status,
            },
        }

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            cursor = conn.execute("SELECT * FROM trade_orders WHERE id = ?", (order_id,))
            row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([d[0] for d in cursor.description], row, strict=False))

    def query_ledger_orders(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        where: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            where.append("status = ?")
            params.append(status)
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM trade_orders" + clause, params).fetchone()[0]
            cursor = conn.execute(
                "SELECT * FROM trade_orders"
                + clause
                + " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            )
            rows = [
                dict(zip([d[0] for d in cursor.description], row, strict=False))
                for row in cursor.fetchall()
            ]
        return {"items": rows, "total": int(total), "limit": limit, "offset": offset}

    def query_fills(
        self,
        limit: int = 50,
        offset: int = 0,
        symbol: str | None = None,
        kind: str | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        where: list[str] = []
        params: list[Any] = []
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        if kind and kind != "all":
            where.append("kind = ?")
            params.append(kind)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM trade_fills" + clause, params).fetchone()[0]
            cursor = conn.execute(
                "SELECT * FROM trade_fills"
                + clause
                + " ORDER BY ts DESC, rowid DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            )
            rows = [
                dict(zip([d[0] for d in cursor.description], row, strict=False))
                for row in cursor.fetchall()
            ]
        return {"items": rows, "total": int(total), "limit": limit, "offset": offset}

    def order_timeline(self, order_id: str) -> dict[str, Any] | None:
        """Full OMS replay for one order: state transitions, fills, positions and audits.

        The timeline is assembled from the normalized ledger plus the append-only
        audit chain. Every entry keeps its source and audit link so a reviewer can
        verify the decision path without trusting the UI.
        """
        with self.lock, self._connect() as conn:
            cursor = conn.execute("SELECT * FROM trade_orders WHERE id = ?", (order_id,))
            row = cursor.fetchone()
            if not row:
                return None
            order = dict(zip([d[0] for d in cursor.description], row, strict=False))

            events = [
                {
                    "id": item[0],
                    "from": item[1],
                    "to": item[2],
                    "ts": item[3],
                    "detail": item[4],
                    "audit_id": item[5],
                }
                for item in conn.execute(
                    "SELECT id, from_status, to_status, ts, detail, audit_id "
                    "FROM order_events WHERE order_id = ? ORDER BY id ASC",
                    (order_id,),
                )
            ]

            cursor = conn.execute(
                "SELECT * FROM trade_fills WHERE order_id = ? ORDER BY ts ASC, rowid ASC",
                (order_id,),
            )
            fills = [
                dict(zip([d[0] for d in cursor.description], item, strict=False))
                for item in cursor.fetchall()
            ]

            cursor = conn.execute(
                "SELECT * FROM trade_positions WHERE order_id = ? ORDER BY opened_at ASC",
                (order_id,),
            )
            positions = [
                dict(zip([d[0] for d in cursor.description], item, strict=False))
                for item in cursor.fetchall()
            ]

            position_ids = [str(item["id"]) for item in positions if item.get("id")]
            audit_ids = {str(item["audit_id"]) for item in events + fills if item.get("audit_id")}
            clauses = ["entity = ?"]
            params: list[Any] = [order_id]
            if audit_ids:
                clauses.append("id IN (" + ",".join("?" for _ in audit_ids) + ")")
                params.extend(sorted(audit_ids))
            if position_ids:
                clauses.append("entity IN (" + ",".join("?" for _ in position_ids) + ")")
                params.extend(position_ids)
            where = "(" + " OR ".join(clauses) + ")"
            if order.get("created_at"):
                where += " AND ts >= ?"
                params.append(order["created_at"])
            audits = [
                _row_to_audit(item)
                for item in conn.execute(
                    SELECT_AUDIT + " WHERE " + where + " ORDER BY seq ASC",
                    params,
                )
            ]

        chain = self.verify_audit()
        audit_by_id = {str(item["id"]): item for item in audits}
        timeline: list[dict[str, Any]] = []
        for item in audits:
            timeline.append(
                {
                    "kind": "audit",
                    "ts": item.get("ts"),
                    "action": item.get("action"),
                    "detail": item.get("detail"),
                    "actor": item.get("actor"),
                    "audit_id": item.get("id"),
                    "seq": item.get("seq"),
                    "before": item.get("before"),
                    "after": item.get("after"),
                }
            )
        for item in events:
            if item.get("audit_id") and str(item["audit_id"]) in audit_by_id:
                continue
            timeline.append(
                {
                    "kind": "state",
                    "ts": item.get("ts"),
                    "action": "STATE",
                    "detail": item.get("detail"),
                    "from": item.get("from"),
                    "to": item.get("to"),
                    "audit_id": item.get("audit_id"),
                    "seq": None,
                }
            )
        for item in fills:
            if item.get("audit_id") and str(item["audit_id"]) in audit_by_id:
                continue
            timeline.append(
                {
                    "kind": "fill",
                    "ts": item.get("ts"),
                    "action": item.get("kind") or "FILL",
                    "detail": f"{item.get('side')} {item.get('qty')} @ {item.get('price')}",
                    "audit_id": item.get("audit_id"),
                    "seq": None,
                }
            )
        timeline.sort(
            key=lambda item: (
                str(item.get("ts") or ""),
                int(item["seq"]) if item.get("seq") is not None else -1,
                0 if item.get("kind") == "audit" else 1,
            )
        )

        filled = float(order.get("filled_qty") or 0) > 0 or order.get("status") in {
            "FILLED",
            "PARTIALLY_FILLED",
        }
        linked = all(
            not item.get("audit_id") or str(item["audit_id"]) in audit_by_id for item in events
        )
        checks = [
            {
                "id": "order",
                "label": "订单主记录",
                "ok": True,
                "detail": f"{order.get('symbol')} {order.get('side')} {order.get('qty')}",
            },
            {
                "id": "events",
                "label": "状态迁移事件",
                "ok": bool(events),
                "detail": f"{len(events)} 条 order_events",
            },
            {
                "id": "audits",
                "label": "决策审计记录",
                "ok": bool(audits),
                "detail": f"{len(audits)} 条审计事件",
            },
            {
                "id": "link",
                "label": "事件与审计关联",
                "ok": linked,
                "detail": "order_events.audit_id 均可解析",
            },
        ]
        if filled:
            checks.append(
                {
                    "id": "fills",
                    "label": "成交明细",
                    "ok": bool(fills),
                    "detail": f"{len(fills)} 条成交",
                }
            )
            checks.append(
                {
                    "id": "positions",
                    "label": "持仓映射",
                    "ok": bool(positions),
                    "detail": f"{len(positions)} 个持仓",
                }
            )
        checks.append(
            {
                "id": "chain",
                "label": "审计哈希链",
                "ok": bool(chain.get("ok")),
                "detail": f"#{chain.get('head_seq')} · {chain.get('key_source')}",
            }
        )
        missing = [item["label"] for item in checks if not item["ok"]]
        return {
            "order": order,
            "events": events,
            "fills": fills,
            "positions": positions,
            "audits": audits,
            "timeline": timeline,
            "checks": checks,
            "complete": not missing,
            "missing": missing,
            "chain": {
                "ok": chain.get("ok"),
                "checked": chain.get("checked"),
                "total": chain.get("total"),
                "head_seq": chain.get("head_seq"),
                "head_hash": chain.get("head_hash"),
                "key_source": chain.get("key_source"),
            },
            "counts": {
                "events": len(events),
                "audits": len(audits),
                "fills": len(fills),
                "positions": len(positions),
                "timeline": len(timeline),
            },
        }

    def oms_audit_summary(self, limit: int = 200) -> dict[str, Any]:
        """Coverage of OMS replay across recent orders (events + audits + fills + positions)."""
        limit = max(1, min(int(limit), 500))
        with self.lock, self._connect() as conn:
            cursor = conn.execute(
                "SELECT id, client_order_id, symbol, side, status, qty, filled_qty, "
                "source, created_at FROM trade_orders "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            )
            orders = [
                dict(zip([d[0] for d in cursor.description], item, strict=False))
                for item in cursor.fetchall()
            ]
            event_counts = {
                row[0]: int(row[1])
                for row in conn.execute(
                    "SELECT order_id, COUNT(*) FROM order_events GROUP BY order_id"
                )
            }
            fill_counts = {
                row[0]: int(row[1])
                for row in conn.execute(
                    "SELECT order_id, COUNT(*) FROM trade_fills "
                    "WHERE order_id IS NOT NULL GROUP BY order_id"
                )
            }
            position_counts = {
                row[0]: int(row[1])
                for row in conn.execute(
                    "SELECT order_id, COUNT(*) FROM trade_positions "
                    "WHERE order_id IS NOT NULL GROUP BY order_id"
                )
            }
            audit_rows = conn.execute(
                "SELECT entity, ts FROM audit_events WHERE action LIKE 'ORDER%'"
            ).fetchall()
        chain = self.verify_audit()
        items: list[dict[str, Any]] = []
        for order in orders:
            order_id = str(order.get("id"))
            created_at = str(order.get("created_at") or "")
            audit_count = sum(
                1
                for entity, ts in audit_rows
                if str(entity) == order_id and (not created_at or str(ts) >= created_at)
            )
            filled = float(order.get("filled_qty") or 0) > 0 or order.get("status") in {
                "FILLED",
                "PARTIALLY_FILLED",
            }
            checks = [
                {"id": "events", "label": "状态迁移", "ok": event_counts.get(order_id, 0) > 0},
                {"id": "audits", "label": "决策审计", "ok": audit_count > 0},
            ]
            if filled:
                checks.append(
                    {"id": "fills", "label": "成交明细", "ok": fill_counts.get(order_id, 0) > 0}
                )
                checks.append(
                    {
                        "id": "positions",
                        "label": "持仓映射",
                        "ok": position_counts.get(order_id, 0) > 0,
                    }
                )
            checks.append({"id": "chain", "label": "哈希链", "ok": bool(chain.get("ok"))})
            missing = [item["label"] for item in checks if not item["ok"]]
            items.append(
                {
                    "id": order_id,
                    "client_order_id": order.get("client_order_id"),
                    "symbol": order.get("symbol"),
                    "side": order.get("side"),
                    "status": order.get("status"),
                    "source": order.get("source"),
                    "created_at": order.get("created_at"),
                    "events": event_counts.get(order_id, 0),
                    "audits": audit_count,
                    "fills": fill_counts.get(order_id, 0),
                    "positions": position_counts.get(order_id, 0),
                    "complete": not missing,
                    "missing": missing,
                }
            )
        replayable = sum(1 for item in items if item["complete"])
        return {
            "total": len(items),
            "replayable": replayable,
            "incomplete": len(items) - replayable,
            "coverage_pct": _round(replayable / len(items) * 100, 2) if items else 0.0,
            "chain": {
                "ok": chain.get("ok"),
                "checked": chain.get("checked"),
                "total": chain.get("total"),
                "head_seq": chain.get("head_seq"),
                "key_source": chain.get("key_source"),
            },
            "items": items,
        }

    def query_ledger_positions(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        where: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            where.append("status = ?")
            params.append(status)
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self.lock, self._connect() as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM trade_positions" + clause, params
            ).fetchone()[0]
            cursor = conn.execute(
                "SELECT * FROM trade_positions"
                + clause
                + " ORDER BY opened_at DESC, rowid DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            )
            rows = [
                dict(zip([d[0] for d in cursor.description], row, strict=False))
                for row in cursor.fetchall()
            ]
        return {"items": rows, "total": int(total), "limit": limit, "offset": offset}

    def reconcile_ledger(
        self,
        orders: list[dict[str, Any]],
        positions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Compare normalized tables with the in-memory snapshot."""
        with self.lock, self._connect() as conn:
            db_orders = {
                row[0]: {
                    "status": row[1],
                    "qty": row[2],
                    "symbol": row[3],
                    "filled_qty": row[4],
                }
                for row in conn.execute(
                    "SELECT id, status, qty, symbol, filled_qty FROM trade_orders"
                )
            }
            db_fills = {
                row[0]: float(row[1] or 0)
                for row in conn.execute(
                    "SELECT order_id, SUM(qty) FROM trade_fills "
                    "WHERE kind IN ('OPEN', 'OPEN_BACKFILL') GROUP BY order_id"
                )
            }
            db_positions = {
                row[0]: {"status": row[1], "qty": row[2], "symbol": row[3]}
                for row in conn.execute("SELECT id, status, qty, symbol FROM trade_positions")
            }
        diffs: list[dict[str, Any]] = []
        for order in orders:
            row = db_orders.get(order["id"])
            if row is None:
                diffs.append({"type": "order_missing", "id": order["id"]})
            else:
                expected_filled = float(
                    order.get(
                        "filled_qty",
                        order.get("qty") if order.get("status") == "FILLED" else 0,
                    )
                    or 0
                )
                if (
                    row["status"] != order.get("status")
                    or abs(float(row["qty"]) - float(order.get("qty", 0))) > 1e-9
                    or abs(float(row["filled_qty"] or 0) - expected_filled) > 1e-9
                ):
                    diffs.append(
                        {
                            "type": "order_mismatch",
                            "id": order["id"],
                            "db": row,
                            "snapshot": order,
                        }
                    )
                fill_qty = db_fills.get(order["id"], 0.0)
                if abs(fill_qty - expected_filled) > 1e-9:
                    diffs.append(
                        {
                            "type": "fill_qty_mismatch",
                            "id": order["id"],
                            "db_fill_qty": fill_qty,
                            "expected": expected_filled,
                        }
                    )
        for order_id in set(db_orders) - {o["id"] for o in orders}:
            diffs.append({"type": "order_extra", "id": order_id})
        for position in positions:
            row = db_positions.get(position["id"])
            if row is None:
                diffs.append({"type": "position_missing", "id": position["id"]})
            elif (
                row["status"] != "OPEN"
                or abs(float(row["qty"]) - float(position.get("qty", 0))) > 1e-9
            ):
                diffs.append(
                    {
                        "type": "position_mismatch",
                        "id": position["id"],
                        "db": row,
                        "snapshot": position,
                    }
                )
        for position_id in set(db_positions) - {p["id"] for p in positions}:
            if db_positions[position_id]["status"] == "OPEN":
                diffs.append({"type": "position_extra_open", "id": position_id})
        return {
            "ok": not diffs,
            "orders_checked": len(orders),
            "positions_checked": len(positions),
            "diffs": diffs[:20],
        }

    # ------------------------------------------------------------- archive / schema
    def audit_between(self, start: str, end: str) -> list[dict[str, Any]]:
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                SELECT_AUDIT + " WHERE ts >= ? AND ts < ? ORDER BY seq ASC",
                (start, end),
            ).fetchall()
        return [_row_to_audit(row) for row in rows]

    def audit_days(self) -> list[str]:
        with self.lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT substr(ts, 1, 10) AS day FROM audit_events ORDER BY day DESC"
            ).fetchall()
        return [str(row[0]) for row in rows if row[0]]

    def sign_text(self, text: str) -> str:
        with self.lock, self._connect() as conn:
            key = self._audit_key(conn)
        return _sign(text, key)

    def verify_text(self, text: str, signature: str) -> bool:
        return hmac.compare_digest(self.sign_text(text), signature)

    def audit_key_source(self) -> str:
        return self._key_source

    def schema_version(self) -> int:
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()
        return int(row[0]) if row else 0

    def daily_summary(self, day: str) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            orders = conn.execute(
                "SELECT COUNT(*), "
                "COALESCE(SUM(CASE WHEN status = 'FILLED' THEN 1 ELSE 0 END), 0) "
                "FROM trade_orders WHERE substr(created_at, 1, 10) = ?",
                (day,),
            ).fetchone()
            fills = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(realized), 0), COALESCE(SUM(qty), 0) "
                "FROM trade_fills WHERE substr(ts, 1, 10) = ?",
                (day,),
            ).fetchone()
            opened = conn.execute(
                "SELECT COUNT(*) FROM trade_positions WHERE substr(opened_at, 1, 10) = ?",
                (day,),
            ).fetchone()[0]
            closed = conn.execute(
                "SELECT COUNT(*) FROM trade_positions WHERE substr(closed_at, 1, 10) = ?",
                (day,),
            ).fetchone()[0]
        return {
            "date": day,
            "schema_version": self.schema_version(),
            "orders_created": int(orders[0] or 0),
            "orders_filled": int(orders[1] or 0),
            "fills": int(fills[0] or 0),
            "closed_qty": _round(fills[2] or 0, 4),
            "realized": _round(fills[1] or 0),
            "positions_opened": int(opened or 0),
            "positions_closed": int(closed or 0),
        }

    # ------------------------------------------------------------- approvals
    def create_approval(self, entry: dict[str, Any]) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO approval_requests "
                "(id, action, reason, payload, requested_by, requested_at, expires_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.get("id"),
                    entry.get("action"),
                    entry.get("reason"),
                    _dump(entry.get("payload")),
                    entry.get("requested_by"),
                    entry.get("requested_at"),
                    entry.get("expires_at"),
                    entry.get("status") or "PENDING",
                ),
            )
        return self.get_approval(str(entry.get("id"))) or dict(entry)

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, action, reason, payload, requested_by, requested_at, expires_at, "
                "status, decided_by, decided_at, executed_at, result, audit_id "
                "FROM approval_requests WHERE id = ?",
                (approval_id,),
            ).fetchone()
        return _row_to_approval(row) if row else None

    def clear_approvals(self) -> None:
        with self.lock, self._connect() as conn:
            conn.execute("DELETE FROM approval_requests")

    def list_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self.lock, self._connect() as conn:
            conn.execute(
                "UPDATE approval_requests SET status = 'EXPIRED' "
                "WHERE status = 'PENDING' AND expires_at < ?",
                (_now(),),
            )
            if status and status != "all":
                rows = conn.execute(
                    "SELECT id, action, reason, payload, requested_by, requested_at, expires_at, "
                    "status, decided_by, decided_at, executed_at, result, audit_id "
                    "FROM approval_requests WHERE status = ? "
                    "ORDER BY requested_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, action, reason, payload, requested_by, requested_at, expires_at, "
                    "status, decided_by, decided_at, executed_at, result, audit_id "
                    "FROM approval_requests ORDER BY requested_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [_row_to_approval(row) for row in rows]

    def update_approval(
        self,
        approval_id: str,
        *,
        status: str,
        decided_by: str | None = None,
        result: dict[str, Any] | None = None,
        audit_id: str | None = None,
        executed: bool = False,
    ) -> dict[str, Any] | None:
        stamp = _now()
        with self.lock, self._connect() as conn:
            conn.execute(
                "UPDATE approval_requests SET status = ?, decided_by = ?, decided_at = ?, "
                "executed_at = ?, result = ?, audit_id = ? WHERE id = ?",
                (
                    status,
                    decided_by,
                    stamp,
                    stamp if executed else None,
                    _dump(result),
                    audit_id,
                    approval_id,
                ),
            )
        return self.get_approval(approval_id)

    # ------------------------------------------------------------- execution quality
    def get_execution_daily(self, day: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as conn:
            row = conn.execute(
                "SELECT date, orders_submitted, orders_filled, orders_rejected, fills, "
                "filled_qty, avg_slippage_pips, p50_latency_ms, p95_latency_ms, "
                "reject_rate_pct, fill_rate_pct, alerts, updated_at FROM execution_daily "
                "WHERE date = ?",
                (day,),
            ).fetchone()
        if not row:
            return None
        return {
            "date": row[0],
            "orders_submitted": int(row[1]),
            "orders_filled": int(row[2]),
            "orders_rejected": int(row[3]),
            "fills": int(row[4]),
            "filled_qty": _round(row[5], 4),
            "avg_slippage_pips": _round(row[6], 3),
            "p50_latency_ms": _round(row[7], 1),
            "p95_latency_ms": _round(row[8], 1),
            "reject_rate_pct": _round(row[9], 2),
            "fill_rate_pct": _round(row[10], 2),
            "alerts": int(row[11]),
            "updated_at": row[12],
        }

    def upsert_execution_daily(self, entry: dict[str, Any]) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO execution_daily (date, orders_submitted, orders_filled, "
                "orders_rejected, fills, filled_qty, avg_slippage_pips, p50_latency_ms, "
                "p95_latency_ms, reject_rate_pct, fill_rate_pct, alerts, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(date) DO UPDATE SET orders_submitted = excluded.orders_submitted, "
                "orders_filled = excluded.orders_filled, orders_rejected = excluded.orders_rejected, "
                "fills = excluded.fills, filled_qty = excluded.filled_qty, "
                "avg_slippage_pips = excluded.avg_slippage_pips, "
                "p50_latency_ms = excluded.p50_latency_ms, p95_latency_ms = excluded.p95_latency_ms, "
                "reject_rate_pct = excluded.reject_rate_pct, fill_rate_pct = excluded.fill_rate_pct, "
                "alerts = excluded.alerts, updated_at = excluded.updated_at",
                (
                    entry["date"],
                    int(entry["orders_submitted"]),
                    int(entry["orders_filled"]),
                    int(entry["orders_rejected"]),
                    int(entry["fills"]),
                    float(entry["filled_qty"]),
                    float(entry["avg_slippage_pips"]),
                    float(entry["p50_latency_ms"]),
                    float(entry["p95_latency_ms"]),
                    float(entry["reject_rate_pct"]),
                    float(entry["fill_rate_pct"]),
                    int(entry.get("alerts", 0)),
                    _now(),
                ),
            )
        return self.get_execution_daily(entry["date"]) or entry

    def aggregate_execution(self, day: str) -> dict[str, Any]:
        with self.lock, self._connect() as conn:
            order_row = conn.execute(
                "SELECT COUNT(*), "
                "COALESCE(SUM(CASE WHEN status = 'FILLED' THEN 1 ELSE 0 END), 0), "
                "COALESCE(SUM(qty), 0), COALESCE(SUM(filled_qty), 0) "
                "FROM trade_orders WHERE substr(created_at, 1, 10) = ?",
                (day,),
            ).fetchone()
            fill_rows = conn.execute(
                "SELECT slippage, latency_ms FROM trade_fills WHERE substr(ts, 1, 10) = ?",
                (day,),
            ).fetchall()
            rejected = conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE action = 'ORDER_REJECTED' "
                "AND substr(ts, 1, 10) = ?",
                (day,),
            ).fetchone()[0]
        orders_submitted = int(order_row[0] or 0)
        orders_filled = int(order_row[1] or 0)
        total_qty = float(order_row[2] or 0)
        filled_qty = float(order_row[3] or 0)
        slippages = [abs(float(row[0])) for row in fill_rows if row[0] is not None]
        latencies = [float(row[1]) for row in fill_rows if row[1] is not None]
        rejected = int(rejected or 0)
        entry = {
            "date": day,
            "orders_submitted": orders_submitted,
            "orders_filled": orders_filled,
            "orders_rejected": rejected,
            "fills": len(fill_rows),
            "filled_qty": _round(filled_qty, 4),
            "avg_slippage_pips": _round(sum(slippages) / len(slippages), 3) if slippages else 0,
            "p50_latency_ms": _round(_percentile(latencies, 50), 1),
            "p95_latency_ms": _round(_percentile(latencies, 95), 1),
            "reject_rate_pct": _round(
                (
                    rejected / (orders_submitted + rejected) * 100
                    if orders_submitted + rejected
                    else 0
                ),
                2,
            ),
            "fill_rate_pct": _round(filled_qty / total_qty * 100 if total_qty else 0, 2),
            "alerts": 0,
        }
        return self.upsert_execution_daily(entry)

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
            "ledger": self.ledger_counts(),
            "schema_version": self.schema_version(),
        }
