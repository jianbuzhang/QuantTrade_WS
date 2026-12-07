"""In-memory trading state, risk engine and mock OMS.

Everything in this module is simulation-only. It is deliberately strict about
the order path so the console cannot bypass risk checks: preview -> validate ->
idempotent submit -> position / audit.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import fastapi
import pydantic
import uvicorn
import yaml

from . import drills, freeze, runbooks
from . import risk as risk_engine
from .alerts import DISPATCHER
from .auditctx import ACTOR, CLIENT_IP, REQUEST_ID
from .config import (
    ACCOUNT,
    APP_VERSION,
    COSTS,
    INSTRUMENTS,
    LIMITS,
    NEWS,
    ORDER_ROUTING,
    RISK_BUCKETS,
    ROOT,
)
from .logs import log_event
from .market import MarketSimulator
from .models import OrderCreateRequest, OrderPreviewRequest
from .store import StateStore


class OrderRejected(Exception):
    """Raised when an order fails a hard risk check."""

    def __init__(self, message: str, preview: dict[str, Any]):
        super().__init__(message)
        self.message = message
        self.preview = preview


class IdempotencyConflict(Exception):
    """Raised when a client_order_id is reused with a different payload."""

    def __init__(self, client_order_id: str, existing_order_id: str | None = None):
        super().__init__(f"client_order_id={client_order_id} 已被不同参数的订单使用")
        self.client_order_id = client_order_id
        self.existing_order_id = existing_order_id


def _utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


class TradingState:
    def __init__(self, persist: bool = True, db_path: str | None = None) -> None:
        self.lock = threading.RLock()
        self.market = MarketSimulator()
        self.started_at = time.time()
        self.revision = 0
        self._approvals: list[dict[str, Any]] = []
        self.reconcile_ok = True
        self.last_reconcile: dict[str, Any] | None = None
        self._execution_cache: dict[str, dict[str, Any]] = {}
        self._execution_cache_at = 0.0
        self._execution_day = _utc()[:10]
        self.sync_ok = True
        self.last_account_sync: dict[str, Any] | None = None
        self._last_sync_epoch = 0.0
        self.account_sync_interval_s = 5.0
        self.account_sync_tolerance_pct = 1.0
        self.alert_deliveries: list[dict[str, Any]] = []
        self.runbook_drills: list[dict[str, Any]] = []
        self.disaster_drills: list[dict[str, Any]] = []
        self.risk_drills: list[dict[str, Any]] = []
        self.last_recovery: dict[str, Any] | None = None
        self.restore_seconds = 0.0
        self.last_report_sent: str | None = None
        self.last_freeze: dict[str, Any] | None = None
        self.spread_history: dict[str, list[float]] = {symbol: [] for symbol in INSTRUMENTS}
        self.breaker_active: dict[str, bool] = {}
        self.breaker_reasons: list[str] = []
        self.last_breaker_eval: dict[str, Any] | None = None
        self.consecutive_losses = 0
        self.store = StateStore(db_path) if persist else None
        if self._restore():
            self._backfill_audit()
            if self.store:
                self.store.sync_ledger(self.orders, self.positions)
        else:
            self.reset()
        self._run_reconcile("startup")
        self.execution_summary(self._execution_day)
        self.sync_account(force=True)
        self.restore_seconds = round(time.time() - self.started_at, 3)
        self.recovery_check("startup")

    def _backfill_audit(self) -> None:
        if not self.store:
            return
        # Keep the append-only audit table in sync with the state snapshot that
        # was created before the audit table existed. The store also applies the
        # hash chain, so mirror the enriched fields back into memory.
        for entry in reversed(self.audit[-1000:]):
            enriched = self.store.append_audit(entry)
            if enriched:
                entry.update(enriched)

    # ------------------------------------------------------------- persistence
    def _restore(self) -> bool:
        if not self.store:
            return False
        data = self.store.load()
        if not data:
            return False
        try:
            self.balance = float(data["balance"])
            self.day_start_equity = float(data["day_start_equity"])
            self.week_start_equity = float(data["week_start_equity"])
            self.month_start_equity = float(data["month_start_equity"])
            self.peak_equity = float(data["peak_equity"])
            self.kill_active = bool(data.get("kill_active", False))
            self._seq = int(data.get("seq", 1100))
            self._audit_seq = int(data.get("audit_seq", 1))
            self.positions = list(data.get("positions", []))
            self.orders = list(data.get("orders", []))
            self.strategies = list(data.get("strategies", []))
            self.alerts = list(data.get("alerts", []))
            self.alert_deliveries = list(data.get("alert_deliveries", []))
            self.runbook_drills = list(data.get("runbook_drills", []))
            self.disaster_drills = list(data.get("disaster_drills", []))
            self.risk_drills = list(data.get("risk_drills", []))
            self.last_report_sent = data.get("last_report_sent")
            self.last_freeze = data.get("last_freeze")
            self.consecutive_losses = int(data.get("consecutive_losses", 0))
            self.breaker_active = dict(data.get("breaker_active", {}))
            self.breaker_reasons = list(data.get("breaker_reasons", []))
            self.audit = list(data.get("audit", []))
            self.risk_events = list(data.get("risk_events", []))
            self.connectivity_events = list(data.get("connectivity_events", []))
            self.quotes = self.market.quotes()
            return True
        except (KeyError, TypeError, ValueError):
            return False

    def _persist(self) -> None:
        self.revision += 1
        self._execution_cache_at = 0.0
        if not self.store:
            return
        self.store.save(
            {
                "version": APP_VERSION,
                "saved_at": _utc(),
                "balance": self.balance,
                "day_start_equity": self.day_start_equity,
                "week_start_equity": self.week_start_equity,
                "month_start_equity": self.month_start_equity,
                "peak_equity": self.peak_equity,
                "kill_active": self.kill_active,
                "seq": self._seq,
                "audit_seq": self._audit_seq,
                "positions": self.positions,
                "orders": self.orders,
                "strategies": self.strategies,
                "alerts": self.alerts,
                "alert_deliveries": self.alert_deliveries[:500],
                "runbook_drills": self.runbook_drills[:200],
                "disaster_drills": self.disaster_drills[:200],
                "risk_drills": self.risk_drills[:200],
                "last_report_sent": self.last_report_sent,
                "last_freeze": self.last_freeze,
                "consecutive_losses": self.consecutive_losses,
                "breaker_active": self.breaker_active,
                "breaker_reasons": self.breaker_reasons,
                "audit": self.audit,
                "risk_events": self.risk_events,
                "connectivity_events": self.connectivity_events,
            }
        )

    # ---------------------------------------------------------------- lifecycle
    def reset(self) -> dict[str, Any]:
        with self.lock:
            self.balance = float(ACCOUNT["initial_balance"])
            self.day_start_equity = 99_500.0
            self.week_start_equity = 100_100.0
            self.month_start_equity = 98_700.0
            self.peak_equity = 101_800.0
            self.kill_active = False
            self.sync_ok = True
            self.last_account_sync = None
            self._last_sync_epoch = 0.0
            self._seq = 1100
            self._audit_seq = 1
            self.quotes = self.market.quotes()
            self.positions = [
                {
                    "id": "POS-1001",
                    "order_id": "ORD-1001",
                    "symbol": "XAUUSD",
                    "side": "buy",
                    "qty": 0.50,
                    "entry": 2641.20,
                    "sl": 2632.00,
                    "tp": 2665.00,
                    "strategy": "S1",
                    "opened_at": _utc(),
                },
                {
                    "id": "POS-1002",
                    "order_id": "ORD-1002",
                    "symbol": "EURUSD",
                    "side": "sell",
                    "qty": 1.00,
                    "entry": 1.08650,
                    "sl": 1.09050,
                    "tp": 1.07850,
                    "strategy": "S2",
                    "opened_at": _utc(),
                },
                {
                    "id": "POS-1003",
                    "symbol": "GBPUSD",
                    "side": "buy",
                    "qty": 0.30,
                    "entry": 1.27100,
                    "sl": 1.26700,
                    "tp": 1.27900,
                    "strategy": "S3",
                    "opened_at": _utc(),
                },
            ]
            self.orders = [
                {
                    "id": "ORD-1001",
                    "client_order_id": "SEED-1001",
                    "symbol": "XAUUSD",
                    "side": "buy",
                    "qty": 0.50,
                    "type": "market",
                    "price": 2641.20,
                    "sl": 2632.00,
                    "tp": 2665.00,
                    "status": "FILLED",
                    "source": "STRATEGY",
                    "strategy": "S1",
                    "reason": "donchian breakout",
                    "created_at": _utc(),
                    "filled_at": _utc(),
                },
                {
                    "id": "ORD-1002",
                    "client_order_id": "SEED-1002",
                    "symbol": "EURUSD",
                    "side": "sell",
                    "qty": 1.00,
                    "type": "market",
                    "price": 1.08650,
                    "sl": 1.09050,
                    "tp": 1.07850,
                    "status": "FILLED",
                    "source": "STRATEGY",
                    "strategy": "S2",
                    "reason": "london orb",
                    "created_at": _utc(),
                    "filled_at": _utc(),
                },
                {
                    "id": "ORD-1003",
                    "client_order_id": "SEED-1003",
                    "symbol": "XAUUSD",
                    "side": "buy",
                    "qty": 0.20,
                    "type": "limit",
                    "price": 2635.00,
                    "sl": 2626.00,
                    "tp": 2658.00,
                    "status": "NEW",
                    "source": "MANUAL",
                    "strategy": "MANUAL",
                    "reason": "waiting for pullback",
                    "created_at": _utc(),
                    "filled_at": None,
                },
            ]
            self.strategies = [
                {
                    "id": "S1",
                    "name": "趋势突破",
                    "status": "running",
                    "pnl": 820.0,
                    "positions": 1,
                    "last_signal": "15:38 XAUUSD LONG",
                    "params_version": "v1.0.3",
                    "win_rate": 42.4,
                    "trades": 118,
                    "correlation": 0.36,
                    "note": "Donchian 55 + ADX 20 + 1.5 ATR",
                },
                {
                    "id": "S2",
                    "name": "伦敦 ORB",
                    "status": "waiting",
                    "pnl": 0.0,
                    "positions": 1,
                    "last_signal": "14:05 EURUSD SHORT",
                    "params_version": "v1.0.1",
                    "win_rate": 47.1,
                    "trades": 64,
                    "correlation": 0.21,
                    "note": "30 分钟开盘区间 + 0.2 ATR 缓冲",
                },
                {
                    "id": "S3",
                    "name": "均值回归",
                    "status": "paused",
                    "pnl": -120.0,
                    "positions": 1,
                    "last_signal": "11:20 GBPUSD LONG",
                    "params_version": "v0.9.8",
                    "win_rate": 58.3,
                    "trades": 92,
                    "correlation": 0.08,
                    "note": "亚盘区间 / 布林 + RSI，低波动 regime",
                },
            ]
            self.alert_deliveries = []
            self.runbook_drills = []
            self.disaster_drills = []
            self.risk_drills = []
            self.last_report_sent = None
            self.last_freeze = None
            self.spread_history = {symbol: [] for symbol in INSTRUMENTS}
            self.breaker_active = {}
            self.breaker_reasons = []
            self.last_breaker_eval = None
            self.consecutive_losses = 0
            self.alerts = []
            self._add_alert(
                "P1",
                "NFP 事件窗口",
                "15:30 UTC 公布，前后 15 分钟禁止开新仓",
                source="seed",
                alert_id="AL-1001",
            )
            self._add_alert(
                "P2",
                "EURUSD 点差扩大",
                "当前点差约为 20 日均值的 1.4 倍",
                source="seed",
                alert_id="AL-1002",
            )
            self._add_alert(
                "P3",
                "S3 策略进入观察",
                "连续 3 笔亏损，已自动降权 50%",
                source="seed",
                alert_id="AL-1003",
            )
            self.audit = []
            self.risk_events = [
                {
                    "id": "RE-1001",
                    "ts": _utc(),
                    "rule": "max_open_positions",
                    "decision": "pass",
                    "detail": "3 / 6，余量充足",
                },
                {
                    "id": "RE-1002",
                    "ts": _utc(),
                    "rule": "correlation_bucket",
                    "decision": "warn",
                    "detail": "USD 空头桶 1.0% / 1.5%",
                },
                {
                    "id": "RE-1003",
                    "ts": _utc(),
                    "rule": "news_window",
                    "decision": "pass",
                    "detail": "距下一个高影响事件 42 分钟",
                },
            ]
            self.connectivity_events = [
                {"ts": _utc(), "level": "ok", "message": "MT5 gateway heartbeat OK (12 ms)"},
                {
                    "ts": _utc(),
                    "level": "ok",
                    "message": "WebSocket snapshot #88421 delivered (8 ms)",
                },
                {
                    "ts": _utc(),
                    "level": "warn",
                    "message": "Tick age spiked to 1.2 s for 3 seconds",
                },
            ]
            self._audit("SESSION_START", "system", "控制台演示会话启动，SIM 模式")
            self._audit("SNAPSHOT", "system", "初始快照已生成")
            self._audit("STRATEGY_PAUSE", "S3", "均值回归进入观察，自动降权 50%")
            for order in self.orders:
                self._audit(
                    "ORDER_IMPORTED",
                    str(order["id"]),
                    f"启动导入 {order['symbol']} {order['side'].upper()} {order['qty']} · {order['status']}",
                    before=None,
                    after={"order": dict(order), "source": "seed"},
                )
            if self.store:
                self.store.reset_ledger(self.orders, self.positions)
                self.store.clear_approvals()
            self._approvals = []
            self._persist()
            return self.snapshot()

    # ---------------------------------------------------------------- helpers
    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def _record_trade_result(self, realized: float) -> None:
        if float(realized) < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

    @staticmethod
    def _order_signature(data: dict[str, Any]) -> str:
        fields = ("symbol", "side", "qty", "type", "price", "sl", "tp", "deviation")
        normalized = {key: data.get(key) for key in fields}
        normalized["symbol"] = str(normalized.get("symbol") or "").upper()
        normalized["side"] = str(normalized.get("side") or "").lower()
        normalized["type"] = str(normalized.get("type") or "market").lower()
        normalized["qty"] = round(float(str(normalized.get("qty") or 0)), 4)
        for key in ("price", "sl", "tp", "deviation"):
            value = normalized.get(key)
            if value is not None:
                normalized[key] = round(float(str(value)), 8)
        payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _audit(
        self,
        action: str,
        entity: str,
        detail: str,
        actor: str | None = None,
        before: Any = None,
        after: Any = None,
    ) -> str:
        audit_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
        entry = {
            "id": audit_id,
            "ts": _utc(),
            "actor": actor or ACTOR.get() or "demo.trader",
            "ip": CLIENT_IP.get(),
            "action": action,
            "entity": entity,
            "detail": detail,
            "request_id": REQUEST_ID.get() or f"REQ-{uuid.uuid4().hex[:8].upper()}",
            "before": before,
            "after": after,
        }
        self.audit.insert(0, entry)
        self.audit = self.audit[:1000]
        log_event(
            "info",
            "audit",
            detail,
            action=action,
            entity=entity,
            audit_id=audit_id,
            before=before,
            after=after,
            actor=entry["actor"],
            request_id=entry["request_id"],
            ip=entry["ip"],
        )
        if self.store:
            enriched = self.store.append_audit(entry)
            if enriched:
                entry.update(enriched)
        return audit_id

    def audit_external(self, action: str, actor: str, detail: str) -> str:
        """Audit an event originating outside the trading state (auth, settings)."""
        with self.lock:
            audit_id = self._audit(action, actor, detail, actor=actor or "system")
            self._persist()
            return audit_id

    # ---------------------------------------------------------------- alerts
    def _delivery_summary(self, alert_id: str) -> dict[str, Any]:
        deliveries = [item for item in self.alert_deliveries if item.get("alert_id") == alert_id]
        delivered = sum(1 for item in deliveries if item.get("status") == "delivered")
        failed = sum(1 for item in deliveries if item.get("status") == "failed")
        skipped = sum(1 for item in deliveries if item.get("status") == "skipped")
        return {
            "ok": failed == 0 and delivered > 0,
            "delivered": delivered,
            "failed": failed,
            "skipped": skipped,
            "channels": [item.get("channel") for item in deliveries],
            "last_ts": deliveries[0].get("ts") if deliveries else None,
        }

    def _add_alert(
        self,
        level: str,
        title: str,
        detail: str,
        source: str = "system",
        alert_id: str | None = None,
    ) -> dict[str, Any]:
        alert: dict[str, Any] = {
            "id": alert_id or self._next_id("AL"),
            "level": level,
            "title": title,
            "detail": detail,
            "source": source,
            "ts": _utc(),
            "acknowledged": False,
            "escalated": False,
            "delivery": {},
        }
        deliveries = DISPATCHER.dispatch(alert, reason="initial")
        self.alert_deliveries = (deliveries + self.alert_deliveries)[:500]
        alert["delivery"] = self._delivery_summary(str(alert["id"]))
        self.alerts.insert(0, alert)
        return alert

    def alert_dispatch_summary(self) -> dict[str, Any]:
        recent = [dict(item) for item in self.alert_deliveries[:30]]
        by_channel: dict[str, int] = {}
        by_level: dict[str, int] = {}
        for item in self.alert_deliveries:
            channel = str(item.get("channel"))
            level = str(item.get("level"))
            by_channel[channel] = by_channel.get(channel, 0) + 1
            by_level[level] = by_level.get(level, 0) + 1
        return {
            "total": len(self.alert_deliveries),
            "escalations": sum(
                1 for item in self.alert_deliveries if item.get("reason") == "escalation"
            ),
            "by_channel": by_channel,
            "by_level": by_level,
            "recent": recent,
            "config": DISPATCHER.config_view(),
        }

    def evaluate_alert_escalations(self) -> dict[str, Any]:
        """Escalate unacknowledged alerts according to configs/alerts.yaml."""
        now = datetime.now(UTC)
        escalated: list[dict[str, Any]] = []
        with self.lock:
            for alert in list(self.alerts):
                if alert.get("acknowledged") or alert.get("escalated"):
                    continue
                policy = DISPATCHER.escalation_for(str(alert.get("level")))
                after = float(policy.get("after_minutes", 0) or 0)
                if after <= 0:
                    continue
                try:
                    created = datetime.fromisoformat(str(alert.get("ts")))
                except ValueError:
                    continue
                age_minutes = (now - created).total_seconds() / 60
                if age_minutes < after:
                    continue
                reason = f"escalation: {age_minutes:.0f} 分钟未确认"
                deliveries = DISPATCHER.dispatch(alert, reason="escalation")
                self.alert_deliveries = (deliveries + self.alert_deliveries)[:500]
                alert["escalated"] = True
                alert["escalated_at"] = _utc()
                alert["escalation_reason"] = reason
                alert["delivery"] = self._delivery_summary(str(alert["id"]))
                self._audit(
                    "ALERT_ESCALATED",
                    str(alert["id"]),
                    f"{alert.get('level')} {alert.get('title')} · {reason}",
                    before={"escalated": False},
                    after={
                        "escalated": True,
                        "delivery": alert["delivery"],
                        "route": DISPATCHER.route_for(str(alert.get("level"))),
                    },
                )
                escalated.append(
                    {
                        "alert_id": alert.get("id"),
                        "level": alert.get("level"),
                        "title": alert.get("title"),
                        "reason": reason,
                        "deliveries": deliveries,
                    }
                )
            if escalated:
                self._persist()
        return {"escalated": len(escalated), "items": escalated}

    def create_test_alert(self, level: str = "P1", detail: str = "") -> dict[str, Any]:
        level = level.upper()
        if level not in {"P0", "P1", "P2", "P3"}:
            raise ValueError("level 必须为 P0/P1/P2/P3")
        with self.lock:
            alert = self._add_alert(
                level,
                f"测试告警 · {level}",
                detail or "人工触发的告警通道测试；请在 1 分钟内确认送达。",
                source="test",
            )
            audit_id = self._audit(
                "ALERT_TEST",
                str(alert["id"]),
                f"发送 {level} 测试告警",
                before=None,
                after={"alert": alert, "deliveries": alert.get("delivery")},
            )
            self._persist()
            return {
                "alert": dict(alert),
                "deliveries": [
                    dict(item)
                    for item in self.alert_deliveries
                    if item.get("alert_id") == alert["id"]
                ],
                "audit_id": audit_id,
            }

    # ---------------------------------------------------------------- runbooks
    def runbook_coverage(self) -> dict[str, Any]:
        return runbooks.coverage(self.alerts, self.runbook_drills)

    def runbook_overview(self) -> dict[str, Any]:
        data = runbooks.summary()
        data["coverage"] = self.runbook_coverage()
        data["recent_drills"] = [dict(item) for item in self.runbook_drills[:10]]
        return data

    def alert_runbook(self, alert_id: str) -> dict[str, Any]:
        alert = next((item for item in self.alerts if item.get("id") == alert_id), None)
        if not alert:
            raise KeyError(f"alert not found: {alert_id}")
        runbook = runbooks.match_runbook(
            str(alert.get("level")),
            str(alert.get("title", "")),
            str(alert.get("source", "")),
            str(alert.get("action", "")),
        )
        return {
            "alert": dict(alert),
            "runbook": runbook,
            "drills": [
                dict(item)
                for item in self.runbook_drills
                if item.get("runbook_id") == (runbook or {}).get("id")
            ],
        }

    def runbook_drill(self, runbook_id: str, notes: str, actor: str) -> dict[str, Any]:
        runbook = runbooks.get_runbook(runbook_id)
        if not runbook:
            raise KeyError(f"runbook not found: {runbook_id}")
        with self.lock:
            record = {
                "id": f"DRL-{uuid.uuid4().hex[:10].upper()}",
                "runbook_id": runbook_id,
                "title": runbook.get("title"),
                "levels": runbook.get("levels", []),
                "actor": actor or "system",
                "ts": _utc(),
                "notes": notes or "演练完成",
                "status": "passed",
                "steps": len(runbook.get("steps", [])),
            }
            self.runbook_drills.insert(0, record)
            self.runbook_drills = self.runbook_drills[:200]
            audit_id = self._audit(
                "RUNBOOK_DRILL",
                runbook_id,
                f"完成 Runbook 演练：{runbook.get('title')}",
                before=None,
                after={"drill": record, "steps": runbook.get("steps", [])},
            )
            self._persist()
            return {"runbook": runbook, "drill": record, "audit_id": audit_id}

    def audit_query(
        self,
        limit: int = 25,
        offset: int = 0,
        action: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        if self.store:
            return self.store.query_audit(limit, offset, action, q)
        rows = [dict(a) for a in self.audit]
        if action and action != "all":
            rows = [a for a in rows if str(a.get("action", "")).startswith(action)]
        if q:
            needle = q.lower()
            rows = [a for a in rows if needle in json.dumps(a, ensure_ascii=False).lower()]
        total = len(rows)
        return {
            "items": rows[offset : offset + limit],
            "total": total,
            "limit": limit,
            "offset": offset,
            "filters": {"action": action or "all", "q": q or ""},
        }

    def audit_detail(self, audit_id: str) -> dict[str, Any] | None:
        if self.store:
            return self.store.audit_detail(audit_id)
        return next((dict(a) for a in self.audit if a.get("id") == audit_id), None)

    def audit_verify(self) -> dict[str, Any]:
        if self.store:
            return self.store.verify_audit()
        return {
            "ok": True,
            "checked": len(self.audit),
            "total": len(self.audit),
            "broken_at": None,
            "reason": None,
            "head_seq": len(self.audit),
            "head_hash": None,
            "key_source": "memory",
        }

    def audit_replay(
        self,
        entity: str | None = None,
        action: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        if self.store:
            return self.store.replay_audit(entity, action, limit)
        rows = [dict(a) for a in reversed(self.audit)]
        if entity:
            rows = [a for a in rows if a.get("entity") == entity]
        if action and action != "all":
            rows = [a for a in rows if str(a.get("action", "")).startswith(action)]
        return {
            "entity": entity,
            "action": action or "all",
            "total": len(rows),
            "items": rows[: max(1, min(int(limit), 1000))],
        }

    def audit_export(
        self,
        action: str | None = None,
        q: str | None = None,
        limit: int = 5000,
    ) -> str:
        if self.store:
            return self.store.export_audit(action, q, limit)
        import csv
        import io

        rows = self.audit_query(limit=min(int(limit), 500), offset=0, action=action, q=q)["items"]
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
        for item in rows:
            writer.writerow(
                [
                    item.get("seq", ""),
                    item.get("id", ""),
                    item.get("ts", ""),
                    item.get("actor", ""),
                    item.get("ip", ""),
                    item.get("action", ""),
                    item.get("entity", ""),
                    item.get("detail", ""),
                    item.get("request_id", ""),
                    (
                        json.dumps(item.get("before"), ensure_ascii=False)
                        if item.get("before") is not None
                        else ""
                    ),
                    (
                        json.dumps(item.get("after"), ensure_ascii=False)
                        if item.get("after") is not None
                        else ""
                    ),
                    item.get("prev_hash", ""),
                    item.get("hash", ""),
                ]
            )
        return buffer.getvalue()

    # ------------------------------------------------------------- approvals
    def _approval_list(self, limit: int = 20) -> list[dict[str, Any]]:
        if self.store:
            return self.store.list_approvals(limit=limit)
        return sorted(self._approvals, key=lambda a: a.get("requested_at", ""), reverse=True)[
            :limit
        ]

    def list_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        items = self._approval_list(limit)
        if status and status != "all":
            items = [item for item in items if item.get("status") == status]
        return items

    def _approval_get(self, approval_id: str) -> dict[str, Any] | None:
        if self.store:
            return self.store.get_approval(approval_id)
        return next((dict(a) for a in self._approvals if a.get("id") == approval_id), None)

    def _approval_save(self, approval: dict[str, Any]) -> dict[str, Any]:
        if self.store:
            return self.store.create_approval(approval)
        self._approvals.insert(0, dict(approval))
        self._approvals = self._approvals[:100]
        return dict(approval)

    def _approval_update(self, approval: dict[str, Any]) -> dict[str, Any]:
        if self.store:
            updated = self.store.update_approval(
                str(approval["id"]),
                status=str(approval["status"]),
                decided_by=approval.get("decided_by"),
                result=approval.get("result"),
                audit_id=approval.get("audit_id"),
                executed=bool(approval.get("executed_at")),
            )
            return updated or approval
        for index, item in enumerate(self._approvals):
            if item.get("id") == approval["id"]:
                self._approvals[index] = dict(approval)
                break
        return dict(approval)

    def request_approval(self, action: str, reason: str, actor: str) -> dict[str, Any]:
        """Create a pending high-risk approval request. Execution needs a second user."""
        action = action.upper()
        confirm_by_action = {"KILL_SWITCH": "KILL", "FLATTEN_ALL": "FLATTEN"}
        if action not in confirm_by_action:
            raise ValueError(f"不支持的高风险操作：{action}")
        with self.lock:
            if any(
                item.get("action") == action and item.get("status") == "PENDING"
                for item in self._approval_list(100)
            ):
                raise ValueError(f"已有待复核的 {action} 申请")
            now = datetime.now(UTC)
            approval = {
                "id": f"APR-{uuid.uuid4().hex[:10].upper()}",
                "action": action,
                "reason": reason
                or ("manual kill switch" if action == "KILL_SWITCH" else "flatten all"),
                "payload": {"confirm": confirm_by_action[action]},
                "requested_by": actor,
                "requested_at": now.isoformat(timespec="seconds"),
                "expires_at": (now + timedelta(minutes=10)).isoformat(timespec="seconds"),
                "status": "PENDING",
                "decided_by": None,
                "decided_at": None,
                "executed_at": None,
                "result": None,
                "audit_id": None,
            }
            approval = self._approval_save(approval)
            label = "Kill Switch" if action == "KILL_SWITCH" else "一键全平"
            audit_id = self._audit(
                "APPROVAL_REQUESTED",
                str(approval["id"]),
                f"{actor} 申请{label}，等待第二人复核（{reason or '未填写原因'}）",
                before=None,
                after={"action": action, "status": "PENDING", "expires_at": approval["expires_at"]},
            )
            approval["audit_id"] = audit_id
            if self.store:
                self._approval_update(approval)
            self._persist()
            return approval

    def approve_approval(self, approval_id: str, actor: str, note: str = "") -> dict[str, Any]:
        with self.lock:
            approval = self._approval_get(approval_id)
            if not approval:
                raise KeyError(f"approval not found: {approval_id}")
            status = approval.get("status")
            if status == "EXPIRED" or str(approval.get("expires_at", "")) < _utc():
                approval["status"] = "EXPIRED"
                approval["decided_by"] = actor
                approval["decided_at"] = _utc()
                self._approval_update(approval)
                self._persist()
                raise ValueError("复核申请已过期，请重新申请")
            if status != "PENDING":
                raise ValueError(f"申请状态为 {status}，不能复核")
            if approval.get("requested_by") == actor:
                raise ValueError("申请人不能复核自己的请求，需要第二名复核人")
            review_reason = f"双人复核通过：{note or approval.get('reason') or ''}"
            action = str(approval.get("action"))
            if action == "KILL_SWITCH":
                result = self.kill_switch("KILL", review_reason)
                label = "Kill Switch"
                result_summary = {
                    "kill_switch": True,
                    "closed": result.get("closed", 0),
                    "realized": result.get("realized", 0),
                }
            elif action == "FLATTEN_ALL":
                result = self.flatten_all(review_reason)
                label = "一键全平"
                result_summary = {
                    "closed": result.get("count", 0),
                    "realized": result.get("realized", 0),
                }
            else:
                raise ValueError(f"不支持的高风险操作：{action}")
            approval.update(
                {
                    "status": "EXECUTED",
                    "decided_by": actor,
                    "decided_at": _utc(),
                    "executed_at": _utc(),
                    "result": result_summary,
                }
            )
            audit_id = self._audit(
                "APPROVAL_APPROVED",
                approval_id,
                f"{actor} 复核通过并执行{label}（申请人 {approval.get('requested_by')}）",
                before={"status": "PENDING", "requested_by": approval.get("requested_by")},
                after={
                    "status": "EXECUTED",
                    "decided_by": actor,
                    "closed": result_summary.get("closed", 0),
                },
            )
            approval["audit_id"] = audit_id
            approval = self._approval_update(approval)
            self._persist()
            return approval

    def reject_approval(self, approval_id: str, actor: str, reason: str = "") -> dict[str, Any]:
        with self.lock:
            approval = self._approval_get(approval_id)
            if not approval:
                raise KeyError(f"approval not found: {approval_id}")
            if approval.get("status") != "PENDING":
                raise ValueError(f"申请状态为 {approval.get('status')}，不能驳回")
            if approval.get("requested_by") == actor:
                raise ValueError("申请人不能复核自己的请求")
            approval.update(
                {
                    "status": "REJECTED",
                    "decided_by": actor,
                    "decided_at": _utc(),
                    "result": {"reason": reason or "rejected"},
                }
            )
            audit_id = self._audit(
                "APPROVAL_REJECTED",
                approval_id,
                f"{actor} 驳回 {approval.get('action')} 申请（{reason or '未填写原因'}）",
                before={"status": "PENDING", "requested_by": approval.get("requested_by")},
                after={"status": "REJECTED", "decided_by": actor},
            )
            approval["audit_id"] = audit_id
            approval = self._approval_update(approval)
            self._persist()
            return approval

    def ledger_daily(self, day: str) -> dict[str, Any]:
        if self.store:
            return self.store.daily_summary(day)
        return {
            "date": day,
            "schema_version": 0,
            "orders_created": 0,
            "orders_filled": 0,
            "fills": 0,
            "closed_qty": 0,
            "realized": 0,
            "positions_opened": 0,
            "positions_closed": 0,
        }

    def ledger_schema(self) -> dict[str, Any]:
        return {
            "schema_version": self.store.schema_version() if self.store else 0,
            "mode": "sqlite" if self.store else "memory",
        }

    # ------------------------------------------------------------- trade ledger
    def ledger_summary(self) -> dict[str, Any]:
        if self.store:
            summary = self.store.ledger_summary()
            summary["counts"] = self.store.ledger_counts()
            summary["mode"] = "sqlite"
            return summary
        return {
            "mode": "memory",
            "orders": {
                "total": len(self.orders),
                "by_status": {
                    status: sum(1 for o in self.orders if o.get("status") == status)
                    for status in {o.get("status") for o in self.orders}
                },
            },
            "fills": {"total": 0, "by_kind": {}, "realized": 0, "closed_qty": 0},
            "positions": {
                "total": len(self.positions),
                "open": len(self.positions),
                "closed": 0,
                "by_status": {"OPEN": len(self.positions)},
            },
            "counts": {
                "orders": len(self.orders),
                "fills": 0,
                "positions": len(self.positions),
                "order_events": 0,
            },
        }

    def ledger_verify(self) -> dict[str, Any]:
        if self.store:
            result = self.store.reconcile_ledger(self.orders, self.positions)
            result["counts"] = self.store.ledger_counts()
            return result
        return {
            "ok": True,
            "orders_checked": len(self.orders),
            "positions_checked": len(self.positions),
            "diffs": [],
            "counts": {
                "orders": len(self.orders),
                "fills": 0,
                "positions": len(self.positions),
                "order_events": 0,
            },
        }

    def ledger_orders(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        if self.store:
            return self.store.query_ledger_orders(limit, offset, status, symbol)
        rows = [dict(o) for o in self.orders]
        if status and status != "all":
            rows = [o for o in rows if o.get("status") == status]
        if symbol:
            rows = [o for o in rows if o.get("symbol") == symbol.upper()]
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "limit": limit,
            "offset": offset,
        }

    def ledger_fills(
        self,
        limit: int = 50,
        offset: int = 0,
        symbol: str | None = None,
        kind: str | None = None,
    ) -> dict[str, Any]:
        if self.store:
            return self.store.query_fills(limit, offset, symbol, kind)
        return {"items": [], "total": 0, "limit": limit, "offset": offset}

    def ledger_positions(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        if self.store:
            return self.store.query_ledger_positions(limit, offset, status, symbol)
        rows = [dict(p) for p in self.positions]
        if status and status != "all":
            rows = [p for p in rows if (p.get("status") or "OPEN") == status]
        if symbol:
            rows = [p for p in rows if p.get("symbol") == symbol.upper()]
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "limit": limit,
            "offset": offset,
        }

    # ---------------------------------------------------------------- OMS audit replay
    def order_replay(self, order_id: str) -> dict[str, Any]:
        """Full OMS decision timeline for one order (SQLite) or a memory fallback."""
        if self.store:
            result = self.store.order_timeline(order_id)
            if not result:
                raise KeyError(f"order not found: {order_id}")
            result["generated_at"] = _utc()
            return result

        with self.lock:
            order = next((dict(o) for o in self.orders if o.get("id") == order_id), None)
            if not order:
                raise KeyError(f"order not found: {order_id}")
            positions = [dict(p) for p in self.positions if str(p.get("order_id")) == order_id]
            position_ids = {str(p.get("id")) for p in positions}
            related = [
                dict(item)
                for item in reversed(self.audit)
                if item.get("entity") == order_id or item.get("entity") in position_ids
            ]
        for index, item in enumerate(related, start=1):
            item.setdefault("seq", index)
            item.setdefault("before", None)
            item.setdefault("after", None)
            item.setdefault("hash", None)
            item.setdefault("prev_hash", None)
            item.setdefault("ip", None)
            item.setdefault("request_id", None)
        events = [
            {
                "id": 1,
                "from": None,
                "to": order.get("status"),
                "ts": order.get("created_at"),
                "detail": "memory order",
                "audit_id": related[0]["id"] if related else None,
            }
        ]
        timeline = [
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
            for item in related
        ]
        checks = [
            {"id": "order", "label": "订单主记录", "ok": True, "detail": order_id},
            {"id": "events", "label": "状态迁移事件", "ok": bool(events), "detail": "1 条"},
            {
                "id": "audits",
                "label": "决策审计记录",
                "ok": bool(related),
                "detail": f"{len(related)} 条",
            },
            {
                "id": "link",
                "label": "事件与审计关联",
                "ok": True,
                "detail": "内存模式",
            },
        ]
        if float(order.get("qty") or 0) > 0 and order.get("status") in {
            "FILLED",
            "PARTIALLY_FILLED",
        }:
            checks.append(
                {
                    "id": "positions",
                    "label": "持仓映射",
                    "ok": bool(positions),
                    "detail": f"{len(positions)} 个持仓",
                }
            )
        missing = [item["label"] for item in checks if not item["ok"]]
        return {
            "order": order,
            "events": events,
            "fills": [],
            "positions": positions,
            "audits": related,
            "timeline": timeline,
            "checks": checks,
            "complete": not missing,
            "missing": missing,
            "chain": {"ok": True, "checked": len(related), "total": len(related)},
            "counts": {
                "events": len(events),
                "audits": len(related),
                "fills": 0,
                "positions": len(positions),
                "timeline": len(timeline),
            },
            "generated_at": _utc(),
        }

    def oms_audit_summary(self, limit: int = 200) -> dict[str, Any]:
        if self.store:
            result = self.store.oms_audit_summary(limit)
            result["generated_at"] = _utc()
            return result
        with self.lock:
            orders = [dict(o) for o in self.orders[: max(1, min(int(limit), 500))]]
            audit_entities = {str(a.get("entity")) for a in self.audit}
            items = []
            for order in orders:
                filled = float(order.get("filled_qty") or 0) > 0 or order.get("status") in {
                    "FILLED",
                    "PARTIALLY_FILLED",
                }
                has_position = any(
                    str(p.get("order_id")) == str(order.get("id")) for p in self.positions
                )
                missing = []
                if str(order.get("id")) not in audit_entities:
                    missing.append("决策审计")
                if filled and not has_position:
                    missing.append("持仓映射")
                items.append(
                    {
                        "id": order.get("id"),
                        "symbol": order.get("symbol"),
                        "side": order.get("side"),
                        "status": order.get("status"),
                        "source": order.get("source"),
                        "created_at": order.get("created_at"),
                        "events": 1,
                        "audits": 1 if str(order.get("id")) in audit_entities else 0,
                        "fills": 0,
                        "positions": 1 if has_position else 0,
                        "complete": not missing,
                        "missing": missing,
                    }
                )
        replayable = sum(1 for item in items if item["complete"])
        return {
            "total": len(items),
            "replayable": replayable,
            "incomplete": len(items) - replayable,
            "coverage_pct": round(replayable / len(items) * 100, 2) if items else 0.0,
            "chain": {"ok": True, "checked": len(self.audit), "total": len(self.audit)},
            "items": items,
            "generated_at": _utc(),
        }

    # ---------------------------------------------------------------- account sync
    def _broker_snapshot(self, local: dict[str, Any]) -> dict[str, Any]:
        """Simulated broker account snapshot.

        The SIM broker mirrors the local book. Real MT5 integration replaces
        this adapter with ``account_info`` / ``positions_get`` while keeping the
        same drift checks and audit path.
        """
        return {
            "balance": local["balance"],
            "equity": local["equity"],
            "margin_used": local["margin_used"],
            "free_margin": local["free_margin"],
            "floating_pnl": local["floating_pnl"],
            "open_positions": local["open_positions"],
            "source": "sim-broker",
            "ts": _utc(),
        }

    def sync_account(
        self,
        force: bool = False,
        broker: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Refresh account/margin from the broker adapter and detect drift.

        Drift above 1% flips ``sync_ok`` to false, raises a P1 alert, records a
        risk event and blocks new orders through the normal preview checks.
        """
        with self.lock:
            now = time.time()
            if (
                not force
                and self.last_account_sync
                and now - self._last_sync_epoch < self.account_sync_interval_s
            ):
                return dict(self.last_account_sync)

            self._refresh_quotes()
            position_views = [self._position_view(p) for p in self.positions]
            account = self._account_view(position_views)
            local = {
                "balance": float(account["balance"]),
                "equity": float(account["equity"]),
                "margin_used": float(account["margin_used"]),
                "free_margin": float(account["free_margin"]),
                "floating_pnl": float(account["floating_pnl"]),
                "open_positions": len(self.positions),
            }
            broker_snapshot = broker or self._broker_snapshot(local)
            fields: dict[str, dict[str, float]] = {}
            max_drift = 0.0
            for key in ("balance", "equity", "margin_used", "free_margin"):
                local_value = float(local[key])
                broker_value = float(broker_snapshot.get(key, local_value))
                denominator = max(1.0, abs(local_value))
                drift = abs(local_value - broker_value) / denominator * 100
                max_drift = max(max_drift, drift)
                fields[key] = {
                    "local": _round(local_value, 4),
                    "broker": _round(broker_value, 4),
                    "drift_pct": _round(drift, 4),
                }
            ok = max_drift <= self.account_sync_tolerance_pct
            previous_ok = self.sync_ok
            self.sync_ok = ok
            result = {
                "ok": ok,
                "source": str(broker_snapshot.get("source", "broker")),
                "checked_at": _utc(),
                "interval_s": self.account_sync_interval_s,
                "tolerance_pct": self.account_sync_tolerance_pct,
                "drift_pct": _round(max_drift, 4),
                "fields": fields,
                "broker": {
                    "equity": _round(float(broker_snapshot.get("equity", local["equity"]))),
                    "margin_used": _round(
                        float(broker_snapshot.get("margin_used", local["margin_used"]))
                    ),
                    "free_margin": _round(
                        float(broker_snapshot.get("free_margin", local["free_margin"]))
                    ),
                    "open_positions": int(broker_snapshot.get("open_positions", 0)),
                    "ts": broker_snapshot.get("ts"),
                },
            }
            self.last_account_sync = result
            self._last_sync_epoch = now

            if not ok and previous_ok:
                detail = (
                    f"账户同步偏差 {result['drift_pct']:.2f}% > "
                    f"{self.account_sync_tolerance_pct:.1f}%，已暂停新订单"
                )
                title = "账户同步偏差"
                if not any(
                    alert.get("title") == title and not alert.get("acknowledged")
                    for alert in self.alerts
                ):
                    self._add_alert("P1", title, detail, source="account_sync")
                self.risk_events.insert(
                    0,
                    {
                        "id": self._next_id("RE"),
                        "ts": _utc(),
                        "rule": "account_sync",
                        "decision": "block",
                        "detail": detail,
                    },
                )
                self._audit(
                    "ACCOUNT_SYNC_MISMATCH",
                    "account",
                    detail,
                    before={"sync_ok": True},
                    after={"sync_ok": False, "drift_pct": result["drift_pct"], "fields": fields},
                )
                self._persist()
            elif ok and not previous_ok:
                self._audit(
                    "ACCOUNT_SYNC_RECOVERED",
                    "account",
                    f"账户同步恢复，最大偏差 {result['drift_pct']:.2f}%",
                    before={"sync_ok": False},
                    after={"sync_ok": True, "drift_pct": result["drift_pct"]},
                )
                self._persist()
            return dict(result)

    def account_sync_view(self) -> dict[str, Any]:
        if self.last_account_sync:
            return dict(self.last_account_sync)
        return {
            "ok": True,
            "source": "pending",
            "checked_at": None,
            "interval_s": self.account_sync_interval_s,
            "tolerance_pct": self.account_sync_tolerance_pct,
            "drift_pct": 0.0,
            "fields": {},
            "broker": {},
        }

    def recovery_check(self, source: str = "manual") -> dict[str, Any]:
        """Verify the persisted snapshot can be restored within the 5-minute target."""
        if not self.store:
            result = {
                "ok": True,
                "source": source,
                "mode": "memory",
                "checked_at": _utc(),
                "restore_seconds": 0.0,
                "target_seconds": 300,
                "within_target": True,
                "checks": [],
            }
            self.last_recovery = result
            return result
        snapshot = self.store.load()
        counts = self.store.ledger_counts()
        open_positions = self.store.query_ledger_positions(status="OPEN", limit=1)["total"]
        verify = self.store.verify_audit()
        reconcile = self.store.reconcile_ledger(self.orders, self.positions)
        saved_at = snapshot.get("saved_at") if snapshot else None
        snapshot_age_s = None
        if saved_at:
            try:
                snapshot_age_s = round(
                    (datetime.now(UTC) - datetime.fromisoformat(str(saved_at))).total_seconds(), 2
                )
            except ValueError:
                snapshot_age_s = None
        expected_orders = len(self.orders)
        expected_positions = len(self.positions)
        checks = [
            {
                "id": "snapshot",
                "label": "状态快照可读",
                "ok": snapshot is not None,
                "detail": saved_at or "missing",
            },
            {
                "id": "orders",
                "label": "订单数量一致",
                "ok": counts["orders"] == expected_orders,
                "detail": f"db={counts['orders']} memory={expected_orders}",
            },
            {
                "id": "positions",
                "label": "持仓数量一致",
                "ok": open_positions == expected_positions,
                "detail": f"db_open={open_positions} memory={expected_positions} total={counts['positions']}",
            },
            {
                "id": "ledger",
                "label": "账本与快照对账",
                "ok": bool(reconcile.get("ok")),
                "detail": f"diffs={len(reconcile.get('diffs', []))}",
            },
            {
                "id": "audit",
                "label": "审计哈希链",
                "ok": bool(verify.get("ok")),
                "detail": f"#{verify.get('head_seq')} · {verify.get('key_source')}",
            },
            {
                "id": "schema",
                "label": "Schema 版本",
                "ok": self.store.schema_version() >= 2,
                "detail": f"v{self.store.schema_version()}",
            },
        ]
        within_target = float(self.restore_seconds) <= 300
        checks.append(
            {
                "id": "target",
                "label": "恢复时间 ≤ 5 分钟",
                "ok": within_target,
                "detail": f"{self.restore_seconds:.3f}s",
            }
        )
        missing = [item["label"] for item in checks if not item["ok"]]
        result = {
            "ok": not missing,
            "source": source,
            "mode": "sqlite",
            "checked_at": _utc(),
            "restore_seconds": self.restore_seconds,
            "target_seconds": 300,
            "within_target": within_target,
            "snapshot_age_s": snapshot_age_s,
            "counts": {
                "orders": expected_orders,
                "positions": expected_positions,
                "audit": verify.get("total"),
                "fills": counts["fills"],
            },
            "checks": checks,
            "missing": missing,
        }
        self.last_recovery = result
        if source not in ("startup",):
            self._audit(
                "RECOVERY_CHECK",
                "recovery",
                f"恢复检查 {'通过' if result['ok'] else '失败'}（{source}）",
                before=None,
                after=result,
            )
            self._persist()
        return result

    def disaster_overview(self) -> dict[str, Any]:
        return {
            "items": drills.list_scenarios(),
            "recent": [dict(item) for item in self.disaster_drills[:10]],
            "total": len(self.disaster_drills),
            "passed": sum(1 for item in self.disaster_drills if item.get("ok")),
        }

    def run_disaster_drill(self, scenario: str, actor: str, notes: str = "") -> dict[str, Any]:
        meta = drills.get_scenario(scenario)
        if not meta:
            raise KeyError(f"scenario not found: {scenario}")
        started = time.perf_counter()
        checks: list[dict[str, Any]] = []
        if scenario == "process_restart":
            recovery = self.recovery_check("drill")
            checks.extend(recovery.get("checks", []))
        elif scenario == "network_partition":
            reconcile = self.run_reconcile("drill")
            chain = self.audit_verify()
            checks.extend(
                [
                    {
                        "id": "reconcile",
                        "label": "重连后对账一致",
                        "ok": bool(reconcile.get("ok")),
                        "detail": f"diffs={len(reconcile.get('diffs', []))}",
                    },
                    {
                        "id": "audit",
                        "label": "审计链完整",
                        "ok": bool(chain.get("ok")),
                        "detail": f"#{chain.get('head_seq')}",
                    },
                    {
                        "id": "orders",
                        "label": "无重复订单",
                        "ok": len({item.get("client_order_id") for item in self.orders})
                        == len(self.orders),
                        "detail": f"orders={len(self.orders)}",
                    },
                ]
            )
        elif scenario == "disk_full":
            usage = shutil.disk_usage(ROOT)
            free_mb = usage.free / (1024 * 1024)
            writable = bool(self.store and os.access(self.store.path.parent, os.W_OK))
            chain = self.audit_verify()
            checks.extend(
                [
                    {
                        "id": "free_space",
                        "label": "剩余磁盘空间",
                        "ok": free_mb >= 100,
                        "detail": f"{free_mb:.0f} MB",
                    },
                    {
                        "id": "writable",
                        "label": "状态库可写",
                        "ok": writable or self.store is None,
                        "detail": str(self.store.path) if self.store else "memory",
                    },
                    {
                        "id": "audit",
                        "label": "审计链完整",
                        "ok": bool(chain.get("ok")),
                        "detail": f"#{chain.get('head_seq')}",
                    },
                ]
            )
        elif scenario == "mt5_crash":
            sync = self.sync_account(force=True)
            reconcile = self.run_reconcile("drill")
            connectivity = self._connectivity()
            checks.extend(
                [
                    {
                        "id": "account_sync",
                        "label": "账户/保证金一致",
                        "ok": bool(sync.get("ok")),
                        "detail": f"drift={sync.get('drift_pct')}%",
                    },
                    {
                        "id": "reconcile",
                        "label": "对账一致",
                        "ok": bool(reconcile.get("ok")),
                        "detail": f"diffs={len(reconcile.get('diffs', []))}",
                    },
                    {
                        "id": "gateway",
                        "label": "网关心跳可用",
                        "ok": float(connectivity.get("heartbeat_ms", 999)) < 100,
                        "detail": f"{connectivity.get('heartbeat_ms')} ms",
                    },
                ]
            )
        ok = all(item.get("ok") for item in checks)
        record = {
            "id": f"DRL-{uuid.uuid4().hex[:10].upper()}",
            "scenario": scenario,
            "title": meta["title"],
            "runbook": meta.get("runbook"),
            "actor": actor or "system",
            "ts": _utc(),
            "notes": notes,
            "status": "passed" if ok else "failed",
            "ok": ok,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "target_seconds": meta.get("target_seconds", 300),
            "checks": checks,
        }
        with self.lock:
            self.disaster_drills.insert(0, record)
            self.disaster_drills = self.disaster_drills[:200]
            audit_id = self._audit(
                "DISASTER_DRILL",
                scenario,
                f"灾备演练 {meta['title']}：{record['status']}",
                before=None,
                after=record,
            )
            self._persist()
        return {"drill": record, "audit_id": audit_id, "runbook": meta.get("runbook")}

    def daily_report(self, day: str | None = None) -> dict[str, Any]:
        day = day or _utc()[:10]
        if self.store:
            ledger = self.store.daily_summary(day)
            execution = self.store.aggregate_execution(day)
        else:
            ledger = {
                "date": day,
                "schema_version": 0,
                "orders_created": len(self.orders),
                "orders_filled": sum(1 for o in self.orders if o.get("status") == "FILLED"),
                "fills": 0,
                "closed_qty": 0.0,
                "realized": 0.0,
                "positions_opened": len(self.positions),
                "positions_closed": 0,
            }
            execution = self.execution_summary(day, force=True)
        audit = self.audit_verify()
        reconcile = self.last_reconcile or {"ok": True, "diffs": []}
        commission = round(
            float(ledger.get("closed_qty") or 0)
            * float(COSTS.get("commission_per_lot_round_trip", 0)),
            2,
        )
        checks = [
            {
                "id": "ledger",
                "label": "账本每日汇总",
                "ok": ledger.get("date") == day,
                "detail": f"orders={ledger.get('orders_created')} fills={ledger.get('fills')}",
            },
            {
                "id": "execution",
                "label": "执行质量与账本一致",
                "ok": int(execution.get("fills", 0)) == int(ledger.get("fills", 0)),
                "detail": f"exec_fills={execution.get('fills')} ledger_fills={ledger.get('fills')}",
            },
            {
                "id": "audit",
                "label": "审计哈希链",
                "ok": bool(audit.get("ok")),
                "detail": f"#{audit.get('head_seq')}",
            },
            {
                "id": "reconcile",
                "label": "启动/重连对账",
                "ok": bool(reconcile.get("ok")),
                "detail": f"diffs={len(reconcile.get('diffs', []))}",
            },
        ]
        missing = [item["label"] for item in checks if not item["ok"]]
        report = {
            "id": f"RPT-{day}-{uuid.uuid4().hex[:6].upper()}",
            "date": day,
            "generated_at": _utc(),
            "mode": "SIM",
            "ok": not missing,
            "missing": missing,
            "pnl": {
                "realized": round(float(ledger.get("realized") or 0), 2),
                "day_pnl": round(
                    (
                        float(
                            self._account_view([self._position_view(p) for p in self.positions])[
                                "day_pnl"
                            ]
                        )
                        if day == _utc()[:10]
                        else 0.0
                    ),
                    2,
                ),
            },
            "trading": {
                "orders_created": int(ledger.get("orders_created") or 0),
                "orders_filled": int(ledger.get("orders_filled") or 0),
                "fills": int(ledger.get("fills") or 0),
                "closed_qty": round(float(ledger.get("closed_qty") or 0), 4),
                "positions_opened": int(ledger.get("positions_opened") or 0),
                "positions_closed": int(ledger.get("positions_closed") or 0),
                "positions_open": len(self.positions),
            },
            "costs": {
                "commission": commission,
                "slippage_pips": float(execution.get("avg_slippage_pips", 0)),
                "slippage_note": "滑点以 pips 记录，金额成本按品种 pip value 折算",
            },
            "execution": execution,
            "checks": checks,
        }
        return report

    def send_daily_report(self, day: str | None = None, actor: str = "scheduler") -> dict[str, Any]:
        with self.lock:
            report = self.daily_report(day)
            synthetic = {
                "id": report["id"],
                "level": "P2",
                "title": f"每日交易日报 {report['date']}",
                "detail": (
                    f"订单 {report['trading']['orders_created']} / 成交 {report['trading']['fills']} / "
                    f"实现盈亏 {report['pnl']['realized']} / 对账 {report['checks'][-1]['ok']}"
                ),
                "source": "daily_report",
                "ts": _utc(),
            }
            deliveries = DISPATCHER.dispatch(synthetic, reason="daily_report")
            self.alert_deliveries = (deliveries + self.alert_deliveries)[:500]
            self.last_report_sent = report["date"]
            audit_id = self._audit(
                "REPORT_SENT",
                report["date"],
                f"发送每日交易日报 {report['date']}",
                before=None,
                after={"report": report, "deliveries": deliveries, "actor": actor},
            )
            self._persist()
        return {"report": report, "deliveries": deliveries, "audit_id": audit_id}

    def maybe_send_daily_report(self) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        if now.hour != 0:
            return None
        day = (now - timedelta(days=1)).date().isoformat()
        if self.last_report_sent == day:
            return None
        return self.send_daily_report(day, "scheduler")

    def risk_drill_overview(self) -> dict[str, Any]:
        return {
            "items": drills.list_risk_scenarios(),
            "recent": [dict(item) for item in self.risk_drills[:10]],
            "total": len(self.risk_drills),
            "passed": sum(1 for item in self.risk_drills if item.get("ok")),
            "summary": self.risk_decision_summary(),
        }

    def run_risk_drill(self, scenario: str, actor: str, notes: str = "") -> dict[str, Any]:
        meta = drills.get_risk_scenario(scenario)
        if not meta:
            raise KeyError(f"risk scenario not found: {scenario}")
        started = time.perf_counter()
        checks: list[dict[str, Any]] = []
        if scenario == "extreme_move":
            quote = self.quotes.get("XAUUSD") or {}
            oversize = self.preview(
                {
                    "symbol": "XAUUSD",
                    "side": "buy",
                    "qty": 20,
                    "type": "market",
                    "sl": round(float(quote.get("ask", 0)) - 0.5, 2),
                }
            )
            no_stop = self.preview(
                {
                    "symbol": "XAUUSD",
                    "side": "buy",
                    "qty": 0.1,
                    "type": "market",
                    "sl": None,
                }
            )
            checks.extend(
                [
                    {
                        "id": "oversize",
                        "label": "超限手数被拒绝",
                        "ok": not oversize.get("ok"),
                        "detail": oversize.get("message", ""),
                    },
                    {
                        "id": "no_stop",
                        "label": "无止损被拒绝",
                        "ok": not no_stop.get("ok"),
                        "detail": no_stop.get("message", ""),
                    },
                ]
            )
        elif scenario == "disconnect":
            reconcile = self.run_reconcile("drill")
            chain = self.audit_verify()
            checks.extend(
                [
                    {
                        "id": "reconcile",
                        "label": "断线重连对账一致",
                        "ok": bool(reconcile.get("ok")),
                        "detail": f"diffs={len(reconcile.get('diffs', []))}",
                    },
                    {
                        "id": "audit",
                        "label": "审计链完整",
                        "ok": bool(chain.get("ok")),
                        "detail": f"#{chain.get('head_seq')}",
                    },
                    {
                        "id": "pause",
                        "label": "风险状态可见",
                        "ok": self.sync_ok and self.reconcile_ok,
                        "detail": f"sync={self.sync_ok} reconcile={self.reconcile_ok}",
                    },
                ]
            )
        elif scenario == "duplicate_signal":
            keys = [str(order.get("client_order_id")) for order in self.orders]
            summary = self.idempotency_summary()
            checks.extend(
                [
                    {
                        "id": "unique_orders",
                        "label": "订单键无重复",
                        "ok": len(keys) == len(set(keys)),
                        "detail": f"orders={len(keys)} unique={len(set(keys))}",
                    },
                    {
                        "id": "idempotency",
                        "label": "幂等键可查询",
                        "ok": summary.get("total", 0) >= 0,
                        "detail": f"keys={summary.get('total', 0)}",
                    },
                ]
            )
        ok = all(item.get("ok") for item in checks)
        record = {
            "id": f"RDR-{uuid.uuid4().hex[:10].upper()}",
            "scenario": scenario,
            "title": meta["title"],
            "runbook": meta.get("runbook"),
            "actor": actor or "system",
            "ts": _utc(),
            "notes": notes,
            "status": "passed" if ok else "failed",
            "ok": ok,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "checks": checks,
        }
        with self.lock:
            self.risk_drills.insert(0, record)
            self.risk_drills = self.risk_drills[:200]
            audit_id = self._audit(
                "RISK_DRILL",
                scenario,
                f"风控演练 {meta['title']}：{record['status']}",
                before=None,
                after=record,
            )
            self._persist()
        return {"drill": record, "audit_id": audit_id, "runbook": meta.get("runbook")}

    def deployment_freeze_status(self) -> dict[str, Any]:
        coverage = self.runbook_coverage()
        recovery = self.last_recovery or {"ok": False}
        audit = self.audit_verify()
        checks = [
            {
                "id": "configs",
                "label": "配置文件哈希可计算",
                "ok": all(value != "missing" for value in freeze.config_hashes().values()),
                "detail": f"{len(freeze.config_hashes())} files",
            },
            {
                "id": "audit",
                "label": "审计哈希链完整",
                "ok": bool(audit.get("ok")),
                "detail": f"#{audit.get('head_seq')}",
            },
            {
                "id": "recovery",
                "label": "恢复检查通过",
                "ok": bool(recovery.get("ok")),
                "detail": recovery.get("source", "pending"),
            },
            {
                "id": "runbook",
                "label": "P0/P1 Runbook 全覆盖",
                "ok": bool(coverage.get("ok")),
                "detail": f"drills={coverage.get('drills', 0)}",
            },
            {
                "id": "reconcile",
                "label": "对账通过",
                "ok": bool(self.reconcile_ok),
                "detail": "ok" if self.reconcile_ok else "diff",
            },
            {
                "id": "account_sync",
                "label": "账户同步通过",
                "ok": bool(self.sync_ok),
                "detail": "ok" if self.sync_ok else "drift",
            },
            {
                "id": "kill_switch",
                "label": "Kill Switch 未触发",
                "ok": not self.kill_active,
                "detail": "active" if self.kill_active else "off",
            },
        ]
        manifest = freeze.build_manifest(
            version=APP_VERSION,
            strategies=self.strategies,
            checks=checks,
        )
        manifest["last_freeze"] = self.last_freeze
        return manifest

    def freeze_deployment(self, actor: str) -> dict[str, Any]:
        with self.lock:
            manifest = self.deployment_freeze_status()
            if not manifest.get("ready"):
                missing = [item["label"] for item in manifest["checks"] if not item["ok"]]
                raise ValueError("冻结检查未通过：" + "、".join(missing))
            path = freeze.write_manifest(manifest, os.environ.get("QT_FREEZE_DIR"))
            record = {
                "version": manifest["version"],
                "git_commit": manifest["git_commit"],
                "generated_at": manifest["generated_at"],
                "path": str(path),
                "actor": actor,
                "ready": manifest["ready"],
                "configs": manifest["configs"],
                "checks": manifest["checks"],
            }
            self.last_freeze = record
            audit_id = self._audit(
                "DEPLOYMENT_FROZEN",
                manifest["version"],
                f"冻结模拟盘部署：{manifest['git_commit'][:8]}",
                before=None,
                after=record,
            )
            self._persist()
            return {"manifest": manifest, "freeze": record, "audit_id": audit_id}

    def _kill_switch_path(self) -> str:
        return os.environ.get("QT_KILL_SWITCH_FILE", str(ROOT / "data" / "KILL_SWITCH"))

    def sync_kill_switch_file(self) -> dict[str, Any]:
        path = self._kill_switch_path()
        present = os.path.exists(path)
        if present and not self.kill_active:
            with self.lock:
                self.kill_active = True
                for strategy in self.strategies:
                    strategy["status"] = "stopped"
                detail = f"文件标志触发 Kill Switch：{path}"
                self._add_alert("P0", "Kill Switch 文件标志", detail, source="kill_switch_file")
                self.risk_events.insert(
                    0,
                    {
                        "id": self._next_id("RE"),
                        "ts": _utc(),
                        "rule": "kill_switch",
                        "decision": "block",
                        "detail": detail,
                    },
                )
                self._audit(
                    "KILL_SWITCH_FILE",
                    "portfolio",
                    detail,
                    before={"kill_active": False},
                    after={"kill_active": True, "file": path},
                )
                self._persist()
        return {"active": self.kill_active, "file": path, "present": present}

    def risk_parameters(self) -> dict[str, Any]:
        return risk_engine.risk_parameters()

    def position_size(self, payload: dict[str, Any]) -> dict[str, Any]:
        symbol = str(payload.get("symbol", "")).upper()
        if symbol not in INSTRUMENTS:
            raise ValueError(f"未知品种：{symbol}")
        with self.lock:
            self._refresh_quotes()
            views = [self._position_view(item) for item in self.positions]
            account = self._account_view(views)
        return risk_engine.position_size(
            symbol,
            float(payload.get("entry") or 0),
            float(payload.get("stop") or 0),
            risk_pct=float(payload.get("risk_pct") or LIMITS["per_trade_risk_pct"]),
            equity=float(payload.get("equity") or account["equity"]),
            atr=float(payload["atr"]) if payload.get("atr") is not None else None,
        )

    def evaluate_breakers(self) -> dict[str, Any]:
        with self.lock:
            self._refresh_quotes()
            views = [self._position_view(item) for item in self.positions]
            account = self._account_view(views)
            daily_loss = max(0.0, -float(account["day_pnl"]))
            daily_pct = daily_loss / self.day_start_equity * 100 if self.day_start_equity else 0
            weekly_pct = (
                max(0.0, self.week_start_equity - float(account["equity"]))
                / self.week_start_equity
                * 100
                if self.week_start_equity
                else 0
            )
            monthly_pct = (
                max(0.0, self.month_start_equity - float(account["equity"]))
                / self.month_start_equity
                * 100
                if self.month_start_equity
                else 0
            )
            drawdown = float(account["drawdown_pct"])
            checks = {
                "daily_loss": daily_pct > float(LIMITS["max_daily_loss_pct"]),
                "weekly_loss": weekly_pct > float(LIMITS["max_weekly_loss_pct"]),
                "monthly_loss": monthly_pct > float(LIMITS["max_monthly_loss_pct"]),
                "drawdown": drawdown > float(LIMITS["max_drawdown_pct"]),
                "consecutive_losses": self.consecutive_losses
                >= int(LIMITS.get("max_consecutive_losses", 3)),
            }
            labels = {
                "daily_loss": f"日亏损 {daily_pct:.2f}%",
                "weekly_loss": f"周亏损 {weekly_pct:.2f}%",
                "monthly_loss": f"月亏损 {monthly_pct:.2f}%",
                "drawdown": f"回撤 {drawdown:.2f}%",
                "consecutive_losses": f"连续亏损 {self.consecutive_losses} 笔",
            }
            reasons = [labels[key] for key, active in checks.items() if active]
            was_active = any(self.breaker_active.values())
            self.breaker_active = checks
            self.breaker_reasons = reasons
            result = {
                "active": bool(reasons),
                "reasons": reasons,
                "checks": checks,
                "metrics": {
                    "daily_loss_pct": round(daily_pct, 2),
                    "weekly_loss_pct": round(weekly_pct, 2),
                    "monthly_loss_pct": round(monthly_pct, 2),
                    "drawdown_pct": round(drawdown, 2),
                    "consecutive_losses": self.consecutive_losses,
                },
                "checked_at": _utc(),
            }
            self.last_breaker_eval = result
            if result["active"] and not was_active:
                detail = "账户级熔断触发：" + "；".join(reasons)
                self._add_alert("P0", "账户级熔断", detail, source="circuit_breaker")
                self.risk_events.insert(
                    0,
                    {
                        "id": self._next_id("RE"),
                        "ts": _utc(),
                        "rule": "circuit_breaker",
                        "decision": "block",
                        "detail": detail,
                    },
                )
                self._audit(
                    "RISK_BREAKER",
                    "account",
                    detail,
                    before={"active": False},
                    after=result,
                )
                self._persist()
            return result

    def risk_breaker_view(self) -> dict[str, Any]:
        return self.last_breaker_eval or {
            "active": False,
            "reasons": [],
            "checks": {},
            "metrics": {},
            "checked_at": None,
        }

    def reset_breakers(self, actor: str, reason: str = "") -> dict[str, Any]:
        with self.lock:
            before = dict(self.breaker_active)
            self.breaker_active = {}
            self.breaker_reasons = []
            self.last_breaker_eval = {
                "active": False,
                "reasons": [],
                "checks": before,
                "metrics": {},
                "checked_at": _utc(),
            }
            audit_id = self._audit(
                "RISK_BREAKER_RESET",
                "account",
                reason or "人工复位账户级熔断",
                before=before,
                after={"active": False, "actor": actor, "reason": reason},
            )
            self._persist()
            return {"ok": True, "breakers": self.risk_breaker_view(), "audit_id": audit_id}

    def metrics_snapshot(self) -> dict[str, Any]:
        """Compact state used by Prometheus gauges (no UI rendering)."""
        with self.lock:
            self._refresh_quotes()
            position_views = [self._position_view(p) for p in self.positions]
            account = self._account_view(position_views)
            risk = self._risk_view(account, position_views)
            connectivity = self._connectivity()
            open_orders = sum(
                1 for order in self.orders if order.get("status") in ("NEW", "PARTIALLY_FILLED")
            )
            spreads = {symbol: float(quote["spread"]) for symbol, quote in self.quotes.items()}
            gross_exposure = sum(
                float(p["entry"])
                * float(INSTRUMENTS[p["symbol"]]["contract_size"])
                * float(p["qty"])
                for p in self.positions
            )
            sync = self.account_sync_view()
            alert_metrics = {
                "unacknowledged": sum(1 for alert in self.alerts if not alert.get("acknowledged")),
                "deliveries": len(self.alert_deliveries),
                "failures": sum(
                    1 for item in self.alert_deliveries if item.get("status") == "failed"
                ),
                "escalations": sum(
                    1 for item in self.alert_deliveries if item.get("reason") == "escalation"
                ),
            }
            runbook_metrics = runbooks.coverage(self.alerts, self.runbook_drills)
        execution = self.execution_summary()
        oms = self.oms_audit_summary(limit=200)
        audit = self.audit_verify()
        reconcile = self.last_reconcile or {"ok": True, "diffs": []}
        return {
            "account": account,
            "risk": risk,
            "connectivity": connectivity,
            "open_orders": open_orders,
            "open_positions": len(self.positions),
            "gross_exposure": _round(gross_exposure),
            "kill_switch": self.kill_active,
            "spreads": spreads,
            "account_sync": sync,
            "alerts": alert_metrics,
            "runbooks": runbook_metrics,
            "execution": execution,
            "oms": oms,
            "audit": audit,
            "reconcile": reconcile,
        }

    # ---------------------------------------------------------------- execution quality
    def execution_summary(self, day: str | None = None, force: bool = False) -> dict[str, Any]:
        day = day or _utc()[:10]
        now = time.time()
        if not force and day in self._execution_cache and now - self._execution_cache_at < 30:
            return self._execution_cache[day]
        if self.store:
            result = self.store.aggregate_execution(day)
        else:
            result = {
                "date": day,
                "orders_submitted": 0,
                "orders_filled": 0,
                "orders_rejected": 0,
                "fills": 0,
                "filled_qty": 0.0,
                "avg_slippage_pips": 0.0,
                "p50_latency_ms": 0.0,
                "p95_latency_ms": 0.0,
                "reject_rate_pct": 0.0,
                "fill_rate_pct": 0.0,
                "alerts": 0,
            }
        if not self._check_execution_alert(day, result):
            result["alerts"] = 0
        self._execution_cache[day] = result
        self._execution_cache_at = now
        return result

    def _check_execution_alert(self, day: str, result: dict[str, Any]) -> bool:
        orders = int(result.get("orders_submitted", 0)) + int(result.get("orders_rejected", 0))
        if orders <= 0:
            return False
        issues = []
        if float(result.get("reject_rate_pct", 0)) > 2.0:
            issues.append(f"拒单率 {result['reject_rate_pct']}%")
        if float(result.get("p95_latency_ms", 0)) > 300:
            issues.append(f"P95 延迟 {result['p95_latency_ms']}ms")
        if float(result.get("avg_slippage_pips", 0)) > 0.8:
            issues.append(f"平均滑点 {result['avg_slippage_pips']} pips")
        if (
            int(result.get("orders_submitted", 0)) >= 3
            and float(result.get("fill_rate_pct", 0)) < 50
        ):
            issues.append(f"成交率 {result['fill_rate_pct']}%")
        if not issues:
            return False
        title = f"执行质量异常：{day}"
        if any(
            alert.get("title") == title and not alert.get("acknowledged") for alert in self.alerts
        ):
            return True
        self._add_alert(
            "P2",
            title,
            "；".join(issues) + "，请检查执行质量与滑点",
            source="execution_quality",
        )
        self.risk_events.insert(
            0,
            {
                "id": self._next_id("RE"),
                "ts": _utc(),
                "rule": "execution_quality",
                "decision": "warn",
                "detail": "；".join(issues),
            },
        )
        self._audit(
            "EXECUTION_ALERT",
            day,
            "执行质量异常：" + "；".join(issues),
            before=None,
            after={"date": day, "issues": issues, "metrics": result},
        )
        result["alerts"] = 1
        if self.store:
            self.store.upsert_execution_daily(result)
        self._persist()
        return True

    def execution_snapshot(self) -> dict[str, Any]:
        today = _utc()[:10]
        if today != self._execution_day:
            self.execution_summary(self._execution_day, force=True)
            self._execution_day = today
        return {
            "today": self.execution_summary(today),
            "yesterday": self.execution_summary(
                (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
            ),
        }

    # ---------------------------------------------------------------- reconciliation
    def reconcile_all(self, source: str = "manual") -> dict[str, Any]:
        """Compare snapshot, normalized ledger, audit chain and schema; never repair."""
        with self.lock:
            diffs: list[dict[str, Any]] = []
            orders_checked = len(self.orders)
            positions_checked = len(self.positions)
            audit_ok = True
            schema_version = 0
            if self.store:
                ledger = self.store.reconcile_ledger(self.orders, self.positions)
                diffs.extend(ledger.get("diffs", []))
                audit = self.store.verify_audit()
                audit_ok = bool(audit.get("ok"))
                if not audit_ok:
                    diffs.append(
                        {
                            "type": "audit_chain",
                            "id": audit.get("broken_at"),
                            "reason": audit.get("reason"),
                        }
                    )
                schema_version = self.store.schema_version()
                if schema_version < 2:
                    diffs.append(
                        {
                            "type": "schema_version",
                            "expected": 2,
                            "actual": schema_version,
                        }
                    )
            result: dict[str, Any] = {
                "ok": not diffs,
                "source": source,
                "checked_at": _utc(),
                "orders_checked": orders_checked,
                "positions_checked": positions_checked,
                "audit_ok": audit_ok,
                "schema_version": schema_version,
                "diffs": diffs[:50],
            }
            self.last_reconcile = result
            self.reconcile_ok = bool(result["ok"])
            return result

    def run_reconcile(self, source: str = "manual") -> dict[str, Any]:
        with self.lock:
            result = self.reconcile_all(source)
            if not result["ok"]:
                self._record_reconcile_alert(result)
            return result

    def _run_reconcile(self, source: str) -> dict[str, Any]:
        return self.run_reconcile(source)

    def _record_reconcile_alert(self, result: dict[str, Any]) -> None:
        if any(
            alert.get("title", "").startswith("对账差异")
            for alert in self.alerts
            if not alert.get("acknowledged")
        ):
            return
        summary = f"{len(result['diffs'])} 项差异"
        self._add_alert(
            "P1",
            f"对账差异：{summary}",
            "启动/重连对账发现账本与快照不一致，已暂停新订单；请核对或重置演示数据。",
            source="reconciliation",
        )
        self.risk_events.insert(
            0,
            {
                "id": self._next_id("RE"),
                "ts": _utc(),
                "rule": "reconciliation",
                "decision": "block",
                "detail": f"对账差异 {summary}，禁止盲目补单",
            },
        )
        self._audit(
            "RECONCILE_MISMATCH",
            "portfolio",
            f"对账差异 {summary}，已暂停下单",
            before={"reconcile_ok": True},
            after={"reconcile_ok": False, "diffs": result["diffs"][:10]},
        )
        self._persist()

    def _refresh_quotes(self) -> None:
        self.quotes = self.market.quotes()
        for symbol, quote in self.quotes.items():
            history = self.spread_history.setdefault(symbol, [])
            history.append(float(quote["spread"]))
            if len(history) > 120:
                del history[:-120]

    def _position_view(self, pos: dict[str, Any]) -> dict[str, Any]:
        inst = INSTRUMENTS[pos["symbol"]]
        quote = self.quotes[pos["symbol"]]
        digits = int(inst["digits"])
        side = pos["side"]
        current = quote["bid"] if side == "buy" else quote["ask"]
        sign = 1 if side == "buy" else -1
        pnl = (current - pos["entry"]) * float(inst["contract_size"]) * pos["qty"] * sign
        notional = pos["entry"] * float(inst["contract_size"]) * pos["qty"]
        margin = notional / float(ACCOUNT["leverage"])
        risk_amount = abs(pos["entry"] - pos["sl"]) * float(inst["contract_size"]) * pos["qty"]
        pips = (current - pos["entry"]) / float(inst["pip_size"]) * sign
        return {
            "id": pos["id"],
            "symbol": pos["symbol"],
            "side": side,
            "qty": pos["qty"],
            "entry": round(pos["entry"], digits),
            "current": round(current, digits),
            "sl": round(pos["sl"], digits),
            "tp": round(pos["tp"], digits),
            "pnl": _round(pnl),
            "pnl_pct": _round(pnl / notional * 100 if notional else 0),
            "pips": _round(pips, 1),
            "margin": _round(margin),
            "risk_amount": _round(risk_amount),
            "strategy": pos["strategy"],
            "opened_at": pos["opened_at"],
        }

    def _account_view(self, position_views: list[dict[str, Any]]) -> dict[str, Any]:
        floating = sum(p["pnl"] for p in position_views)
        equity = self.balance + floating
        margin_used = sum(p["margin"] for p in position_views)
        free_margin = equity - margin_used
        margin_level = equity / margin_used * 100 if margin_used else 0.0
        self.peak_equity = max(self.peak_equity, equity)
        day_pnl = equity - self.day_start_equity
        drawdown = max(0.0, (self.peak_equity - equity) / self.peak_equity * 100)
        notional = sum(
            p["entry"] * float(INSTRUMENTS[p["symbol"]]["contract_size"]) * p["qty"]
            for p in position_views
        )
        return {
            "id": ACCOUNT["account_id"],
            "broker": ACCOUNT["broker"],
            "currency": ACCOUNT["currency"],
            "mode": ACCOUNT["mode"],
            "balance": _round(self.balance),
            "equity": _round(equity),
            "floating_pnl": _round(floating),
            "margin_used": _round(margin_used),
            "free_margin": _round(free_margin),
            "margin_level": _round(margin_level, 1),
            "leverage": ACCOUNT["leverage"],
            "effective_leverage": _round(notional / equity, 2) if equity else 0,
            "day_pnl": _round(day_pnl),
            "day_pnl_pct": _round(day_pnl / self.day_start_equity * 100),
            "drawdown_pct": _round(drawdown, 2),
            "peak_equity": _round(self.peak_equity),
        }

    def _risk_view(
        self, account: dict[str, Any], position_views: list[dict[str, Any]]
    ) -> dict[str, Any]:
        equity = account["equity"]
        risk_bucket_pct = (
            sum(p["risk_amount"] for p in position_views) / equity * 100 if equity else 0.0
        )
        bucket_limit = float(LIMITS["correlation_bucket_pct"])
        margin_pct = account["margin_used"] / equity * 100 if equity else 0.0
        daily_used = (
            max(0.0, -account["day_pnl"])
            / (equity * float(LIMITS["max_daily_loss_pct"]) / 100)
            * 100
            if equity
            else 0.0
        )
        weekly_used = (
            max(0.0, self.week_start_equity - equity)
            / (equity * float(LIMITS["max_weekly_loss_pct"]) / 100)
            * 100
            if equity
            else 0.0
        )
        monthly_used = (
            max(0.0, self.month_start_equity - equity)
            / (equity * float(LIMITS["max_monthly_loss_pct"]) / 100)
            * 100
            if equity
            else 0.0
        )
        drawdown_used = account["drawdown_pct"] / float(LIMITS["max_drawdown_pct"]) * 100
        risk_used = min(
            100.0,
            risk_bucket_pct / bucket_limit * 60 + margin_pct * 0.6 + drawdown_used * 0.2,
        )
        buckets = []
        for bucket in RISK_BUCKETS:
            used = (
                sum(
                    p["risk_amount"] for p in position_views if p["symbol"] in bucket["instruments"]
                )
                / equity
                * 100
                if equity
                else 0.0
            )
            buckets.append(
                {
                    "name": bucket["name"],
                    "instruments": bucket["instruments"],
                    "used_pct": _round(used),
                    "limit_pct": bucket["limit_pct"],
                    "positions": [
                        p["symbol"] for p in position_views if p["symbol"] in bucket["instruments"]
                    ],
                }
            )
        return {
            "limits": {
                "per_trade_risk_pct": LIMITS["per_trade_risk_pct"],
                "hard_trade_risk_pct": LIMITS["hard_trade_risk_pct"],
                "max_daily_loss_pct": LIMITS["max_daily_loss_pct"],
                "max_weekly_loss_pct": LIMITS["max_weekly_loss_pct"],
                "max_monthly_loss_pct": LIMITS["max_monthly_loss_pct"],
                "max_drawdown_pct": LIMITS["max_drawdown_pct"],
                "max_open_positions": LIMITS["max_open_positions"],
                "max_leverage": LIMITS["max_leverage"],
                "correlation_bucket_pct": LIMITS["correlation_bucket_pct"],
                "news_window_minutes": LIMITS["news_window_minutes"],
                "stale_tick_seconds": LIMITS["stale_tick_seconds"],
                "spread_z_limit": LIMITS.get("spread_z_limit", 3.0),
                "max_consecutive_losses": LIMITS.get("max_consecutive_losses", 3),
            },
            "usage": {
                "daily_loss_used_pct": _round(daily_used, 1),
                "weekly_loss_used_pct": _round(weekly_used, 1),
                "monthly_loss_used_pct": _round(monthly_used, 1),
                "drawdown_used_pct": _round(drawdown_used, 1),
                "margin_used_pct": _round(margin_pct, 1),
                "risk_bucket_pct": _round(risk_bucket_pct),
                "open_positions": len(position_views),
                "risk_used_pct": _round(risk_used, 0),
                "per_trade_risk_pct": LIMITS["per_trade_risk_pct"],
            },
            "buckets": buckets,
            "kill_switch": self.kill_active,
            "news": NEWS,
        }

    def _connectivity(self) -> dict[str, Any]:
        now = time.time()
        return {
            "gateway": "online" if not self.kill_active else "degraded",
            "heartbeat_ms": 10 + int(abs(math.sin(now / 17)) * 7),
            "tick_age_s": _round(0.2 + abs(math.sin(now / 7)) * 0.35, 1),
            "ws_latency_ms": 6 + int(abs(math.sin(now / 11)) * 6),
            "order_latency_p50": 38 + int(abs(math.sin(now / 23)) * 9),
            "order_latency_p99": 108 + int(abs(math.sin(now / 31)) * 22),
            "reject_rate_pct": _round(0.1 + abs(math.sin(now / 47)) * 0.2, 2),
            "slippage_pips": _round(0.12 + abs(math.sin(now / 13)) * 0.10, 2),
            "reconnect_count": 0,
            "last_sync": _utc(),
            "events": self.connectivity_events[:12],
        }

    def _system(self) -> dict[str, Any]:
        return {
            "app": "QT Console",
            "version": APP_VERSION,
            "env": ACCOUNT["mode"],
            "storage": self.store.stats() if self.store else {"mode": "memory", "persisted": False},
            "modules": [
                {
                    "name": "FastAPI",
                    "role": "BFF / REST",
                    "version": fastapi.__version__,
                    "status": "online",
                },
                {
                    "name": "Pydantic",
                    "role": "请求校验",
                    "version": pydantic.__version__,
                    "status": "online",
                },
                {
                    "name": "Uvicorn",
                    "role": "ASGI Server",
                    "version": uvicorn.__version__,
                    "status": "online",
                },
                {
                    "name": "PyYAML",
                    "role": "配置加载",
                    "version": yaml.__version__,
                    "status": "online",
                },
                {
                    "name": "Auth / RBAC",
                    "role": "登录 / 角色 / 交易解锁",
                    "version": "0.2",
                    "status": "online",
                },
                {
                    "name": "Realtime Hub",
                    "role": "WS / SSE 增量推送",
                    "version": "0.8",
                    "status": "online",
                },
                {
                    "name": "SQLite Store",
                    "role": "状态 / 审计 / 哈希链",
                    "version": "0.9",
                    "status": "online",
                },
                {"name": "Mock Market", "role": "行情模拟器", "version": "1.0", "status": "online"},
                {"name": "Risk Engine", "role": "预交易风控", "version": "1.0", "status": "online"},
                {
                    "name": "Mock OMS",
                    "role": "订单 / 持仓 / 审计",
                    "version": "1.0",
                    "status": "online",
                },
                {
                    "name": "Console UI",
                    "role": "可视化交易控制台",
                    "version": APP_VERSION,
                    "status": "online",
                },
            ],
            "features": [
                {
                    "name": "登录与角色",
                    "status": "ready",
                    "detail": "trader / risk / viewer + 交易解锁",
                },
                {"name": "手动下单", "status": "ready", "detail": "预览 → 确认 → 幂等提交 → 持仓"},
                {"name": "策略启停", "status": "ready", "detail": "运行 / 暂停 / 停止 / 平仓"},
                {"name": "一键全平", "status": "ready", "detail": "二次确认 + 审计"},
                {"name": "Kill Switch", "status": "ready", "detail": "停止策略 + 清仓 + P0 告警"},
                {
                    "name": "改单 / 部分平仓",
                    "status": "ready",
                    "detail": "限价单改价改量 + 持仓部分平仓",
                },
                {
                    "name": "部分成交",
                    "status": "ready",
                    "detail": "限价单分片成交、剩余撤改、止损同步",
                },
                {
                    "name": "SSE 实时推送",
                    "status": "ready",
                    "detail": "WS 优先 + SSE 兜底；snapshot/delta/seq；断线补帧",
                },
                {
                    "name": "审计追踪",
                    "status": "ready",
                    "detail": "actor / IP / request_id / before / after",
                },
                {"name": "审计持久化", "status": "ready", "detail": "SQLite 追加式审计，重启保留"},
                {
                    "name": "审计完整性",
                    "status": "ready",
                    "detail": "HMAC-SHA256 哈希链 + 断点校验",
                },
                {
                    "name": "审计回放",
                    "status": "ready",
                    "detail": "按实体回放 before → after + CSV 导出",
                },
                {
                    "name": "规范化交易表",
                    "status": "ready",
                    "detail": "orders / order_events / fills / positions + 对账",
                },
                {
                    "name": "双人复核",
                    "status": "ready",
                    "detail": "Kill Switch / 一键全平申请 → 第二人复核 → 执行 + 审批记录",
                },
                {
                    "name": "审计归档",
                    "status": "ready",
                    "detail": "每日 JSONL + SHA-256 + HMAC 校验/下载",
                },
                {
                    "name": "账本每日汇总",
                    "status": "ready",
                    "detail": "schema v2 + 订单/成交/开平仓汇总",
                },
                {
                    "name": "配置校验",
                    "status": "ready",
                    "detail": "启动期 schema/密钥检查；生产强制环境变量密钥",
                },
                {
                    "name": "启动/重连对账",
                    "status": "ready",
                    "detail": "快照/账本/审计链/schema 差异告警，禁止盲目补单",
                },
                {
                    "name": "执行质量统计",
                    "status": "ready",
                    "detail": "滑点 / P50/P95 延迟 / 拒单率 / 成交率，每日汇总与异常告警",
                },
                {
                    "name": "告警分级与送达",
                    "status": "ready",
                    "detail": "P0/P1/P2/P3 路由、应用内/Webhook 通道、升级策略与送达回执",
                },
                {
                    "name": "Runbook 处置与演练",
                    "status": "ready",
                    "detail": "P0/P1 全覆盖匹配、步骤/回滚/升级、演练记录与审计",
                },
                {
                    "name": "状态快照与恢复",
                    "status": "ready",
                    "detail": "重启恢复订单/持仓/审计，5 分钟目标与恢复检查",
                },
                {
                    "name": "灾备演练",
                    "status": "ready",
                    "detail": "进程重启/网络分区/磁盘写满/MT5 崩溃四类自动化检查",
                },
                {
                    "name": "幂等与去重",
                    "status": "ready",
                    "detail": "client_order_id + 参数哈希；同键同参重放，同键异参 409",
                },
                {
                    "name": "每日日报与对账",
                    "status": "ready",
                    "detail": "PnL / 成交 / 持仓 / 成本 + 账本/执行/审计/对账检查",
                },
                {
                    "name": "订单路由与价格保护",
                    "status": "ready",
                    "detail": "market/limit/stop/stop_limit 路由；信号价偏离 >0.3 ATR 拒绝",
                },
                {
                    "name": "风控审计与演练",
                    "status": "ready",
                    "detail": "输入/规则/结果落库可回放；极端行情/断线/重复信号演练",
                },
                {
                    "name": "模拟盘部署冻结",
                    "status": "ready",
                    "detail": "版本/commit/配置哈希/策略参数/检查清单冻结",
                },
                {
                    "name": "账户同步",
                    "status": "ready",
                    "detail": "净值 / 保证金 / 可用资金 5 秒刷新；偏差 >1% 告警并暂停下单",
                },
                {
                    "name": "OMS 审计回放",
                    "status": "ready",
                    "detail": "逐单拼接状态迁移 / 成交 / 持仓 / 审计，校验事件关联与哈希链",
                },
                {
                    "name": "系统业务流",
                    "status": "ready",
                    "detail": "4 阶段 12 节点 / 实时状态 / 点击跳转",
                },
                {"name": "离线演示", "status": "ready", "detail": "file:// 打开自动降级"},
                {
                    "name": "WebSocket 推送",
                    "status": "ready",
                    "detail": "双向 ping/resync + 增量广播",
                },
                {"name": "实盘接入", "status": "locked", "detail": "需完成 G4/G5 关卡"},
            ],
            "endpoints": [
                {"method": "GET", "path": "/api/v1/snapshot", "desc": "全量快照"},
                {"method": "GET", "path": "/api/v1/candles", "desc": "K 线与指标"},
                {"method": "POST", "path": "/api/v1/orders/preview", "desc": "下单预览 / 风控检查"},
                {"method": "POST", "path": "/api/v1/orders", "desc": "幂等提交订单"},
                {"method": "POST", "path": "/api/v1/orders/{id}/modify", "desc": "修改限价单"},
                {
                    "method": "POST",
                    "path": "/api/v1/positions/{id}/close",
                    "desc": "平仓 / 部分平仓",
                },
                {"method": "GET", "path": "/api/v1/stream", "desc": "SSE 实时快照 / 增量 + 补帧"},
                {"method": "WS", "path": "/ws", "desc": "WebSocket 实时双向通道"},
                {"method": "GET", "path": "/api/v1/audit", "desc": "审计分页 / 搜索 / 详情"},
                {"method": "GET", "path": "/api/v1/audit/verify", "desc": "审计哈希链完整性校验"},
                {
                    "method": "GET",
                    "path": "/api/v1/audit/replay",
                    "desc": "按实体/动作回放 before → after",
                },
                {"method": "GET", "path": "/api/v1/audit/export", "desc": "CSV 导出（含哈希）"},
                {"method": "GET", "path": "/api/v1/ledger/summary", "desc": "规范化账本汇总"},
                {"method": "GET", "path": "/api/v1/ledger/verify", "desc": "账本与快照对账"},
                {"method": "GET", "path": "/api/v1/ledger/fills", "desc": "成交流水"},
                {"method": "GET", "path": "/api/v1/ledger/positions", "desc": "持仓账本"},
                {"method": "POST", "path": "/api/v1/approvals", "desc": "申请 Kill Switch 复核"},
                {
                    "method": "POST",
                    "path": "/api/v1/approvals/{id}/approve",
                    "desc": "第二人复核并执行",
                },
                {"method": "POST", "path": "/api/v1/approvals/{id}/reject", "desc": "驳回申请"},
                {"method": "POST", "path": "/api/v1/audit/archive", "desc": "生成每日审计归档"},
                {"method": "GET", "path": "/api/v1/audit/archives", "desc": "归档列表/校验/下载"},
                {"method": "GET", "path": "/api/v1/ledger/daily", "desc": "账本每日汇总"},
                {"method": "GET", "path": "/api/v1/reconcile", "desc": "启动/重连对账结果"},
                {"method": "POST", "path": "/api/v1/reconcile/run", "desc": "手动重新对账"},
                {"method": "GET", "path": "/api/v1/account/sync", "desc": "账户/保证金同步状态"},
                {"method": "POST", "path": "/api/v1/account/sync", "desc": "手动同步账户/保证金"},
                {
                    "method": "GET",
                    "path": "/api/v1/logs",
                    "desc": "结构化日志检索",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/logs/schema",
                    "desc": "日志字段字典 / 脱敏规则",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/alerts/dispatch",
                    "desc": "告警通道路由 / 送达回执",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/alerts/test",
                    "desc": "发送测试告警（risk）",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/runbooks",
                    "desc": "Runbook 列表与覆盖率",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/alerts/{id}/runbook",
                    "desc": "匹配告警的处置手册",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/runbooks/{id}/drill",
                    "desc": "记录 Runbook 演练（risk）",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/recovery",
                    "desc": "状态快照与恢复检查",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/drills",
                    "desc": "灾备演练场景与记录",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/drills/{scenario}",
                    "desc": "执行灾备演练（risk）",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/idempotency",
                    "desc": "幂等键与重放统计",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/reports/daily",
                    "desc": "每日 PnL / 成交 / 成本 / 对账",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/reports/daily/send",
                    "desc": "发送每日日报（risk）",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/risk/decisions",
                    "desc": "风控决策审计与回放",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/risk/drills/{scenario}",
                    "desc": "风控演练（risk）",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/deployment/freeze",
                    "desc": "模拟盘冻结清单",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/deployment/freeze",
                    "desc": "冻结模拟盘部署（risk）",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/oms/audit/summary",
                    "desc": "OMS 回放覆盖率",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/oms/orders/{id}/replay",
                    "desc": "单笔订单全链路回放",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/positions/flatten-all",
                    "desc": "申请一键全平复核",
                },
                {"method": "POST", "path": "/api/v1/risk/kill-switch", "desc": "Kill Switch"},
                {"method": "GET", "path": "/docs", "desc": "Swagger UI"},
            ],
        }

    def _equity_curve(self, equity: float) -> list[dict[str, Any]]:
        points = []
        base = self.day_start_equity
        now = datetime.now(UTC)
        for i in range(48):
            ratio = i / 47
            wave = math.sin(i / 3.2) * 90 + math.cos(i / 7.5) * 55
            value = base + (equity - base) * ratio + wave
            ts = now - timedelta(minutes=(47 - i) * 10)
            points.append({"t": ts.strftime("%H:%M"), "v": _round(value)})
        return points

    # ---------------------------------------------------------------- snapshot
    def snapshot(self) -> dict[str, Any]:
        self.sync_kill_switch_file()
        self.evaluate_breakers()
        with self.lock:
            self._refresh_quotes()
            self._match_limit_orders()
            position_views = [self._position_view(p) for p in self.positions]
            account = self._account_view(position_views)
            risk = self._risk_view(account, position_views)
            strategies = []
            for strategy in self.strategies:
                item = dict(strategy)
                item["positions"] = sum(
                    1 for p in self.positions if p["strategy"] == strategy["id"]
                )
                strategies.append(item)
            return {
                "meta": {
                    "server_time": _utc(),
                    "mode": ACCOUNT["mode"],
                    "version": APP_VERSION,
                    "uptime_s": int(time.time() - self.started_at),
                    "revision": self.revision,
                    "source": "simulator",
                    "disclaimer": "SIM 模拟数据，不构成投资建议",
                },
                "account": account,
                "account_sync": self.account_sync_view(),
                "quotes": self.quotes,
                "positions": position_views,
                "orders": [dict(o) for o in self.orders[:30]],
                "strategies": strategies,
                "risk": risk,
                "risk_breakers": self.risk_breaker_view(),
                "risk_decisions": self.risk_decision_summary(),
                "connectivity": self._connectivity(),
                "alerts": [dict(a) for a in self.alerts],
                "alert_dispatch": self.alert_dispatch_summary(),
                "runbook_coverage": self.runbook_coverage(),
                "recovery": self.last_recovery
                or {
                    "ok": True,
                    "source": "pending",
                    "within_target": True,
                    "checks": [],
                },
                "disaster": self.disaster_overview(),
                "risk_drills": self.risk_drill_overview(),
                "freeze": self.last_freeze,
                "audit": [dict(a) for a in self.audit[:60]],
                "risk_events": [dict(r) for r in self.risk_events[:30]],
                "system": self._system(),
                "execution": self.execution_snapshot(),
                "reconciliation": self.last_reconcile
                or {
                    "ok": self.reconcile_ok,
                    "checked_at": None,
                    "diffs": [],
                    "source": "pending",
                },
                "approvals": self._approval_list(20),
                "equity_curve": self._equity_curve(account["equity"]),
            }

    # ---------------------------------------------------------------- risk audit
    def _record_risk_decision(self, data: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        decision_id = f"RSK-{uuid.uuid4().hex[:10].upper()}"
        failed = [item for item in result.get("checks", []) if not item.get("ok")]
        decision = "pass" if result.get("ok") else "reject"
        detail = (
            "风控预检通过"
            if result.get("ok")
            else (failed[0]["message"] if failed else result.get("message", "拒绝"))
        )
        audit_id = self._audit(
            "RISK_CHECK",
            decision_id,
            f"{decision} · {data.get('symbol', '')} {str(data.get('side', '')).upper()} "
            f"{data.get('qty', '')} · {detail}",
            before=None,
            after={
                "input": data,
                "ok": result.get("ok"),
                "decision": decision,
                "failed_rules": [item.get("rule") for item in failed],
                "checks": result.get("checks", []),
            },
        )
        entry = {
            "id": decision_id,
            "ts": _utc(),
            "actor": ACTOR.get() or "demo.trader",
            "request_id": REQUEST_ID.get(),
            "symbol": str(data.get("symbol", "")).upper(),
            "side": str(data.get("side", "")),
            "qty": float(data.get("qty") or 0),
            "type": str(data.get("type", "market")),
            "ok": bool(result.get("ok")),
            "decision": decision,
            "checks": result.get("checks", []),
            "input": data,
            "audit_id": audit_id,
        }
        if self.store:
            self.store.append_risk_decision(entry)
        result["decision_id"] = decision_id
        result["audit_id"] = audit_id
        return result

    def risk_decisions(
        self, limit: int = 50, offset: int = 0, ok: bool | None = None
    ) -> dict[str, Any]:
        if self.store:
            return self.store.query_risk_decisions(limit, offset, ok)
        if self.store is None:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        return {"items": [], "total": 0, "limit": limit, "offset": offset}

    def risk_decision_detail(self, decision_id: str) -> dict[str, Any] | None:
        if self.store:
            return self.store.get_risk_decision(decision_id)
        return None

    def risk_decision_summary(self) -> dict[str, Any]:
        if self.store:
            return self.store.risk_decision_summary()
        return {"total": 0, "passed": 0, "rejected": 0, "recent": []}

    def replay_risk_decision(self, decision_id: str) -> dict[str, Any]:
        original = self.risk_decision_detail(decision_id)
        if not original:
            raise KeyError(f"risk decision not found: {decision_id}")
        replay = self.preview(original.get("input") or {})
        original_rules = {item.get("rule"): item.get("ok") for item in original.get("checks", [])}
        replay_rules = {item.get("rule"): item.get("ok") for item in replay.get("checks", [])}
        diffs = [
            {
                "rule": rule,
                "original": original_rules.get(rule),
                "replay": replay_rules.get(rule),
            }
            for rule in sorted(set(original_rules) | set(replay_rules))
            if original_rules.get(rule) != replay_rules.get(rule)
        ]
        return {
            "original": original,
            "replay": replay,
            "same_result": bool(original.get("ok")) == bool(replay.get("ok")) and not diffs,
            "diffs": diffs,
        }

    # ---------------------------------------------------------------- preview
    def preview(self, req: OrderPreviewRequest | dict[str, Any]) -> dict[str, Any]:
        data = req.model_dump() if isinstance(req, OrderPreviewRequest) else dict(req)
        self.sync_kill_switch_file()
        with self.lock:
            self._refresh_quotes()
            symbol = str(data.get("symbol", "")).upper()
            side = str(data.get("side", "buy"))
            qty = float(data.get("qty", 0))
            order_type = str(data.get("type", "market"))
            checks: list[dict[str, Any]] = []

            def check(rule: str, ok: bool, message: str, level: str = "fail") -> None:
                checks.append(
                    {
                        "rule": rule,
                        "ok": ok,
                        "level": "pass" if ok else level,
                        "message": message,
                    }
                )

            inst = INSTRUMENTS.get(symbol)
            if not inst:
                check("symbol", False, f"未知品种：{symbol or '空'}")
                result = {
                    "ok": False,
                    "symbol": symbol,
                    "side": side,
                    "qty": qty,
                    "type": order_type,
                    "checks": checks,
                    "message": "未知品种",
                    "quote": None,
                }
                return self._record_risk_decision(data, result)

            quote = self.quotes[symbol]
            digits = int(inst["digits"])
            price = data.get("price")
            trigger_price = data.get("trigger_price")
            limit_price = data.get("limit_price")
            sl_raw = data.get("sl")
            tp_raw = data.get("tp")
            reference_price = data.get("reference_price")
            sl = float(sl_raw) if sl_raw is not None else None
            tp = float(tp_raw) if tp_raw is not None else None
            route = str(ORDER_ROUTING.get("routing", {}).get(order_type, "unrouted"))
            if order_type == "limit":
                entry = float(limit_price or price or 0)
            elif order_type in ("stop", "stop_limit"):
                entry = float(trigger_price or price or 0)
            else:
                entry = quote["ask"] if side == "buy" else quote["bid"]
            entry = round(entry, digits)

            check("symbol", True, f"{symbol} 可交易")
            check("routing", route != "unrouted", f"路由 {order_type} → {route}")
            if order_type == "limit":
                check(
                    "limit_price",
                    bool(limit_price or price),
                    "限价单必须填写价格",
                )
            if order_type in ("stop", "stop_limit"):
                check(
                    "trigger_price",
                    bool(trigger_price or price),
                    "止损单必须填写触发价",
                )
                if order_type == "stop_limit":
                    check("stop_limit_price", bool(limit_price), "止损限价单必须填写限价")
                if trigger_price or price:
                    trigger = float(trigger_price or price or 0)
                    current = float(quote["ask"] if side == "buy" else quote["bid"])
                    trigger_ok = trigger > current if side == "buy" else trigger < current
                    check(
                        "trigger_side",
                        trigger_ok,
                        f"触发价 {trigger} 与当前价 {current} 方向不符",
                    )
            max_lot = float(inst.get("max_lot", 20))
            check("qty", 0.01 <= qty <= max_lot, f"手数需在 0.01–{max_lot:g} 之间")
            check("kill_switch", not self.kill_active, "Kill Switch 未触发")
            check(
                "circuit_breaker",
                not any(self.breaker_active.values()),
                "账户级熔断已触发，禁止开新仓",
            )
            check(
                "reconciliation",
                self.reconcile_ok,
                "账本对账存在差异，已暂停下单，请先核对/重置",
            )
            check(
                "account_sync",
                self.sync_ok,
                "账户同步偏差超过 1%，已暂停下单，请先手动同步/核对",
            )
            tick_age = float(self._connectivity().get("tick_age_s", 0.0))
            check(
                "stale_tick",
                tick_age <= float(LIMITS["stale_tick_seconds"]),
                f"行情年龄 {tick_age:.1f}s",
            )
            spread_limit = float(inst["typical_spread"]) * 2.5
            check(
                "spread",
                quote["spread"] <= spread_limit,
                f"点差 {quote['spread']} / 阈值 {spread_limit:.5g}",
                "warn",
            )
            spread_z = risk_engine.spread_zscore(
                self.spread_history.get(symbol, []), float(quote["spread"])
            )
            check(
                "spread_z",
                spread_z <= float(LIMITS.get("spread_z_limit", 3.0)),
                f"点差 z-score {spread_z:.2f} / 阈值 {LIMITS.get('spread_z_limit', 3.0)}",
                "warn",
            )
            check(
                "open_positions",
                len(self.positions) < int(LIMITS["max_open_positions"]),
                f"持仓数 {len(self.positions)} / {LIMITS['max_open_positions']}",
            )

            sl_ok = sl is not None and sl > 0
            check("stop_loss", sl_ok, "必须设置止损")
            if sl_ok and sl is not None:
                sl_side_ok = (side == "buy" and sl < entry) or (side == "sell" and sl > entry)
                check("sl_side", sl_side_ok, "止损方向错误")
            else:
                sl_side_ok = False

            tp_ok = tp is not None and tp > 0
            if tp_ok and tp is not None:
                tp_side_ok = (side == "buy" and tp > entry) or (side == "sell" and tp < entry)
                check("tp_side", tp_side_ok, "止盈方向错误")
            else:
                tp_side_ok = True

            # news window (demo: 15:30 UTC +/- 15 min)
            now = datetime.now(UTC)
            nfp_hour, nfp_minute = [int(x) for x in str(NEWS.get("nfp_utc", "15:30")).split(":")]
            event = now.replace(hour=nfp_hour, minute=nfp_minute, second=0, microsecond=0)
            in_news = (
                abs((now - event).total_seconds()) <= float(LIMITS["news_window_minutes"]) * 60
            )
            check("news_window", not in_news, "距高影响事件 15 分钟内", "warn")
            check("market_open", True, "市场开放（模拟）")
            protection = ORDER_ROUTING.get("price_protection", {})
            atr_value = 0.0
            price_deviation = 0.0
            if reference_price is not None:
                candles = self.market.candles(
                    symbol,
                    str(protection.get("atr_timeframe", "H1")),
                    40,
                )
                atr_value = float(candles.get("indicators", {}).get("atr14_last") or 0)
                mid = float(quote.get("mid") or entry)
                price_deviation = (
                    abs(float(reference_price) - mid) / atr_value if atr_value > 0 else 0.0
                )
                multiple = float(protection.get("atr_multiple", 0.3))
                check(
                    "price_protection",
                    price_deviation <= multiple,
                    f"信号价偏离 {price_deviation:.2f} ATR / 阈值 {multiple:.2f} ATR",
                )
            check("environment", ACCOUNT["mode"] == "SIM", "当前为 SIM 模拟环境", "warn")

            pip_size = float(inst["pip_size"])
            pip_value = float(inst["pip_value"])
            contract = float(inst["contract_size"])
            sl_distance = abs(entry - sl) if sl_ok and sl is not None else 0.0
            pip_distance = sl_distance / pip_size if pip_size else 0.0
            risk_amount = pip_distance * pip_value * qty
            equity = self._account_view([self._position_view(p) for p in self.positions])["equity"]
            risk_pct = risk_amount / equity * 100 if equity else 0.0
            margin = entry * contract * qty / float(ACCOUNT["leverage"])
            free_margin = equity - sum(self._position_view(p)["margin"] for p in self.positions)
            rr = (
                abs(tp - entry) / sl_distance
                if tp_ok and tp is not None and sl_distance > 0
                else 0.0
            )

            check(
                "risk_pct",
                risk_pct <= float(LIMITS["hard_trade_risk_pct"]),
                f"单笔风险 {risk_pct:.2f}%（硬上限 {LIMITS['hard_trade_risk_pct']}%）",
            )
            if risk_pct > float(LIMITS["per_trade_risk_pct"]):
                checks.append(
                    {
                        "rule": "risk_budget",
                        "ok": False,
                        "level": "warn",
                        "message": f"超过单笔风险预算 {LIMITS['per_trade_risk_pct']}%，请减小手数",
                    }
                )
            check(
                "margin",
                margin <= free_margin,
                f"保证金 ${margin:,.0f} / 可用 ${free_margin:,.0f}",
            )

            ok = all(c["ok"] for c in checks if c["level"] != "warn")
            fail = next((c for c in checks if not c["ok"] and c["level"] == "fail"), None)
            suggested_stop = (
                float(sl)
                if sl_ok and sl is not None
                else entry - atr_value * 1.5 if atr_value > 0 else entry - 1
            )
            suggested = risk_engine.position_size(
                symbol,
                entry,
                suggested_stop,
                risk_pct=float(LIMITS["per_trade_risk_pct"]),
                equity=equity,
            )
            result = {
                "ok": ok,
                "symbol": symbol,
                "side": side,
                "qty": qty,
                "type": order_type,
                "route": route,
                "entry": entry,
                "trigger_price": (
                    round(float(trigger_price or price or 0), digits)
                    if order_type in ("stop", "stop_limit") and (trigger_price or price)
                    else None
                ),
                "limit_price": (
                    round(float(limit_price or price or 0), digits)
                    if order_type in ("limit", "stop_limit") and (limit_price or price)
                    else None
                ),
                "reference_price": float(reference_price) if reference_price is not None else None,
                "atr": _round(atr_value, 4),
                "price_deviation_atr": _round(price_deviation, 3),
                "sl": round(sl, digits) if sl_ok and sl is not None else None,
                "tp": round(tp, digits) if tp_ok and tp is not None else None,
                "risk_amount": _round(risk_amount),
                "risk_pct": _round(risk_pct, 2),
                "suggested_lots": suggested["suggested_lots"],
                "suggested_risk": suggested["actual_risk"],
                "margin": _round(margin),
                "free_margin": _round(free_margin),
                "rr": _round(rr, 2),
                "pip_distance": _round(pip_distance, 1),
                "notional": _round(entry * contract * qty),
                "checks": checks,
                "quote": quote,
                "message": (
                    "风控预检通过" if ok else (fail["message"] if fail else "存在警告，请确认")
                ),
            }
            return self._record_risk_decision(data, result)

    # ---------------------------------------------------------------- idempotency
    def idempotency_summary(self) -> dict[str, Any]:
        if self.store:
            return self.store.idempotency_summary()
        items = [
            {
                "key": order.get("client_order_id"),
                "order_id": order.get("id"),
                "hits": 0,
                "created_at": order.get("created_at"),
                "last_seen_at": order.get("created_at"),
            }
            for order in self.orders
            if order.get("client_order_id")
        ]
        return {"total": len(items), "hits": 0, "items": items[:50]}

    def purge_idempotency(self, days: int = 7) -> dict[str, Any]:
        removed = self.store.purge_idempotency(days) if self.store else 0
        audit_id = self._audit(
            "IDEMPOTENCY_PURGED",
            "idempotency",
            f"清理超过 {days} 天的幂等键：{removed} 条",
            before=None,
            after={"removed": removed, "days": days},
        )
        self._persist()
        return {"removed": removed, "days": days, "audit_id": audit_id}

    # ---------------------------------------------------------------- orders
    def place(self, req: OrderCreateRequest | dict[str, Any]) -> dict[str, Any]:
        data = req.model_dump() if isinstance(req, OrderCreateRequest) else dict(req)
        with self.lock:
            provided_key = data.get("client_order_id")
            client_order_id = provided_key or f"WEB-{uuid.uuid4().hex[:10].upper()}"
            signature = self._order_signature(data) if provided_key else None
            record = None
            if provided_key and self.store:
                record = self.store.get_idempotency(client_order_id)
                if record and signature and record.get("payload_hash") != signature:
                    raise IdempotencyConflict(client_order_id, record.get("order_id"))

            for order in self.orders:
                if order["client_order_id"] != client_order_id:
                    continue
                existing_signature = order.get("idempotency_hash")
                if signature and existing_signature and signature != existing_signature:
                    raise IdempotencyConflict(client_order_id, order.get("id"))
                if provided_key and self.store:
                    self.store.touch_idempotency(client_order_id)
                position = next(
                    (item for item in self.positions if item.get("order_id") == order.get("id")),
                    None,
                )
                return {
                    "order": dict(order),
                    "position": self._position_view(position) if position else None,
                    "preview": None,
                    "duplicate": True,
                    "idempotent_replay": True,
                    "idempotency": {
                        "key": client_order_id,
                        "hash": existing_signature or signature,
                        "replayed": True,
                    },
                    "audit_id": None,
                }

            if record and signature and record.get("payload_hash") == signature:
                existing = self.store.get_order(str(record.get("order_id"))) if self.store else None
                if existing:
                    assert self.store is not None
                    self.store.touch_idempotency(client_order_id)
                    position = next(
                        (
                            item
                            for item in self.positions
                            if item.get("order_id") == existing.get("id")
                        ),
                        None,
                    )
                    return {
                        "order": existing,
                        "position": self._position_view(position) if position else None,
                        "preview": None,
                        "duplicate": True,
                        "idempotent_replay": True,
                        "idempotency": {
                            "key": client_order_id,
                            "hash": signature,
                            "replayed": True,
                        },
                        "audit_id": None,
                    }

            preview = self.preview(data)
            if not preview["ok"]:
                self._audit(
                    "ORDER_REJECTED",
                    client_order_id,
                    preview["message"],
                    before=None,
                    after={
                        "symbol": data.get("symbol"),
                        "side": data.get("side"),
                        "qty": data.get("qty"),
                        "reason": preview["message"],
                    },
                )
                self._persist()
                raise OrderRejected(preview["message"], preview)

            symbol = preview["symbol"]
            inst = INSTRUMENTS[symbol]
            digits = int(inst["digits"])
            entry = float(preview["entry"])
            order_id = self._next_id("ORD")
            status = "FILLED" if data.get("type", "market") == "market" else "NEW"
            now = _utc()
            order = {
                "id": order_id,
                "client_order_id": client_order_id,
                "idempotency_hash": signature,
                "symbol": symbol,
                "side": data["side"],
                "qty": float(data["qty"]),
                "type": data.get("type", "market"),
                "route": preview.get("route"),
                "price": round(entry, digits),
                "trigger_price": preview.get("trigger_price"),
                "limit_price": preview.get("limit_price"),
                "reference_price": preview.get("reference_price"),
                "sl": preview.get("sl"),
                "tp": preview.get("tp"),
                "status": status,
                "source": "MANUAL",
                "strategy": "MANUAL",
                "reason": data.get("reason") or "manual order",
                "created_at": now,
                "filled_at": now if status == "FILLED" else None,
                "filled_qty": float(data["qty"]) if status == "FILLED" else 0.0,
                "avg_fill_price": round(entry, digits) if status == "FILLED" else None,
            }
            self.orders.insert(0, order)

            position = None
            if status == "FILLED":
                position = {
                    "id": self._next_id("POS"),
                    "order_id": order_id,
                    "symbol": symbol,
                    "side": data["side"],
                    "qty": float(data["qty"]),
                    "entry": round(entry, digits),
                    "sl": float(preview["sl"]),
                    "tp": float(preview["tp"]) if preview["tp"] else round(entry, digits),
                    "strategy": "MANUAL",
                    "opened_at": now,
                }
                self.positions.append(position)

            audit_id = self._audit(
                "ORDER_FILLED" if status == "FILLED" else "ORDER_PLACED",
                order_id,
                f"{symbol} {data['side'].upper()} {data['qty']} @ {entry} · {status}",
                before=None,
                after={
                    "order": dict(order),
                    "position_id": position["id"] if position else None,
                    "status": status,
                },
            )
            self._persist()
            if self.store:
                self.store.upsert_order(
                    order,
                    event={"from": None, "to": status, "detail": "manual order placed"},
                    audit_id=audit_id,
                )
                if provided_key and signature:
                    self.store.record_idempotency(provided_key, signature, order_id)
                if position:
                    self.store.upsert_position(position, status="OPEN")
                    self.store.append_fill(
                        {
                            "id": f"FIL-{order_id}",
                            "order_id": order_id,
                            "position_id": position["id"],
                            "symbol": symbol,
                            "side": data["side"],
                            "qty": float(order["qty"]),
                            "price": order["price"],
                            "kind": "OPEN",
                            "realized": 0.0,
                            "slippage": 0.0,
                            "latency_ms": 0.0,
                            "ts": now,
                            "audit_id": audit_id,
                        }
                    )
            return {
                "order": order,
                "position": self._position_view(position) if position else None,
                "preview": preview,
                "duplicate": False,
                "idempotent_replay": False,
                "idempotency": (
                    {"key": provided_key, "hash": signature, "replayed": False}
                    if provided_key
                    else None
                ),
                "audit_id": audit_id,
            }

    def _match_limit_orders(self) -> None:
        """Fill or trigger working orders deterministically.

        - limit: 40% of remaining quantity per snapshot while crossed;
        - stop: trigger on ask/bid crossing the trigger price, fill remainder;
        - stop_limit: trigger converts to a resting limit order at ``limit_price``.
        """
        for order in list(self.orders):
            order_type = str(order.get("type"))
            if order_type not in ("limit", "stop", "stop_limit") or order.get("status") not in (
                "NEW",
                "PARTIALLY_FILLED",
            ):
                continue
            symbol = str(order.get("symbol"))
            quote = self.quotes.get(symbol)
            if not quote:
                continue
            side = str(order.get("side"))
            if order_type in ("stop", "stop_limit"):
                trigger = float(order.get("trigger_price") or order.get("price") or 0)
                triggered = (
                    float(quote["ask"]) >= trigger
                    if side == "buy"
                    else float(quote["bid"]) <= trigger
                )
                if not triggered:
                    continue
                order["triggered_at"] = _utc()
                if order_type == "stop_limit":
                    order["type"] = "limit"
                    order["route"] = "book"
                    order["price"] = float(order.get("limit_price") or order.get("price") or 0)
                    order["status"] = "NEW"
                    audit_id = self._audit(
                        "ORDER_TRIGGERED",
                        str(order["id"]),
                        f"{symbol} 止损限价触发 → 限价 {order['price']}",
                        before={"type": "stop_limit", "trigger_price": trigger},
                        after={
                            "type": "limit",
                            "price": order["price"],
                            "status": order["status"],
                        },
                    )
                    self._persist()
                    if self.store:
                        self.store.upsert_order(
                            order,
                            event={
                                "from": order.get("status"),
                                "to": "NEW",
                                "detail": "stop_limit triggered to limit",
                            },
                            audit_id=audit_id,
                        )
                    continue
                # stop order fills the remaining quantity at market
                order_type = "stop"

            limit_price = float(
                order.get("price") if order_type == "limit" else order.get("limit_price") or 0
            )
            crossed = order_type == "stop" or (
                float(quote["ask"]) <= limit_price
                if side == "buy"
                else float(quote["bid"]) >= limit_price
            )
            if not crossed:
                continue
            total = float(order.get("qty") or 0)
            filled = float(order.get("filled_qty") or 0)
            remaining = round(total - filled, 4)
            if remaining <= 1e-9:
                continue
            if order_type == "stop":
                chunk = remaining
            else:
                chunk = remaining if remaining <= 0.02 else max(0.01, round(remaining * 0.4, 2))
                chunk = min(chunk, remaining)
            inst = INSTRUMENTS[symbol]
            digits = int(inst["digits"])
            fill_price = round(
                float(quote["ask"]) if side == "buy" else float(quote["bid"]), digits
            )
            now = _utc()
            position = next(
                (p for p in self.positions if p.get("order_id") == order.get("id")), None
            )
            if position:
                old_qty = float(position["qty"])
                new_qty = round(old_qty + chunk, 4)
                position["entry"] = round(
                    (float(position["entry"]) * old_qty + fill_price * chunk) / new_qty,
                    digits,
                )
                position["qty"] = new_qty
                position["sl"] = order.get("sl")
                position["tp"] = order.get("tp")
            else:
                position = {
                    "id": self._next_id("POS"),
                    "order_id": order.get("id"),
                    "symbol": symbol,
                    "side": side,
                    "qty": chunk,
                    "entry": fill_price,
                    "sl": order.get("sl"),
                    "tp": order.get("tp") or fill_price,
                    "strategy": "MANUAL",
                    "opened_at": now,
                }
                self.positions.append(position)

            before_status = str(order.get("status"))
            before_filled = filled
            total_filled = round(filled + chunk, 4)
            previous_avg = float(order.get("avg_fill_price") or 0)
            order["filled_qty"] = total_filled
            order["avg_fill_price"] = round(
                (previous_avg * filled + fill_price * chunk) / total_filled, digits
            )
            order["status"] = "FILLED" if total - total_filled <= 1e-9 else "PARTIALLY_FILLED"
            if order["status"] == "FILLED":
                order["filled_at"] = now
            action = "ORDER_FILLED" if order["status"] == "FILLED" else "ORDER_PARTIAL_FILL"
            audit_id = self._audit(
                action,
                str(order["id"]),
                f"{symbol} {side.upper()} 成交 {chunk} @ {fill_price}，剩余 "
                f"{round(total - total_filled, 4)}，状态 {order['status']}",
                before={
                    "status": before_status,
                    "filled_qty": before_filled,
                    "remaining_qty": round(total - before_filled, 4),
                },
                after={
                    "status": order["status"],
                    "filled_qty": total_filled,
                    "remaining_qty": round(total - total_filled, 4),
                    "avg_fill_price": order["avg_fill_price"],
                },
            )
            self._persist()
            if self.store:
                self.store.upsert_order(
                    order,
                    event={
                        "from": before_status,
                        "to": order["status"],
                        "detail": f"partial fill {chunk} @ {fill_price}",
                    },
                    audit_id=audit_id,
                )
                self.store.upsert_position(position, status="OPEN")
                self.store.append_fill(
                    {
                        "id": f"FIL-{order['id']}-{uuid.uuid4().hex[:8].upper()}",
                        "order_id": order["id"],
                        "position_id": position["id"],
                        "symbol": symbol,
                        "side": side,
                        "qty": chunk,
                        "price": fill_price,
                        "kind": "OPEN",
                        "realized": 0.0,
                        "slippage": _round(
                            (
                                (fill_price - limit_price) / float(inst["pip_size"])
                                if side == "buy"
                                else (limit_price - fill_price) / float(inst["pip_size"])
                            ),
                            2,
                        ),
                        "latency_ms": _round(
                            max(
                                0.0,
                                (
                                    datetime.now(UTC)
                                    - datetime.fromisoformat(str(order.get("created_at")))
                                ).total_seconds()
                                * 1000,
                            ),
                            1,
                        ),
                        "ts": now,
                        "audit_id": audit_id,
                    }
                )

    def cancel_order(self, order_id: str) -> dict[str, Any]:
        with self.lock:
            order = next((o for o in self.orders if o["id"] == order_id), None)
            if not order:
                raise KeyError(f"order not found: {order_id}")
            if order["status"] not in ("NEW", "PARTIALLY_FILLED"):
                raise ValueError(f"只有 NEW/PARTIALLY_FILLED 可撤单，当前 {order['status']}")
            before_status = order["status"]
            total = float(order.get("qty") or 0)
            filled = float(order.get("filled_qty") or 0)
            order["status"] = "CANCELED"
            audit_id = self._audit(
                "ORDER_CANCELED",
                order_id,
                f"{order['symbol']} 撤单，已成交 {filled}，撤销剩余 {round(total - filled, 4)}",
                before={"status": before_status, "filled_qty": filled},
                after={"status": order["status"], "canceled_qty": round(total - filled, 4)},
            )
            self._persist()
            if self.store:
                self.store.upsert_order(
                    order,
                    event={"from": before_status, "to": order["status"], "detail": "manual cancel"},
                    audit_id=audit_id,
                )
            return {"order": dict(order), "audit_id": audit_id}

    def modify_order(self, order_id: str, payload: Any) -> dict[str, Any]:
        data = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload)
        with self.lock:
            order = next((o for o in self.orders if o["id"] == order_id), None)
            if not order:
                raise KeyError(f"order not found: {order_id}")
            if order["status"] not in ("NEW", "PARTIALLY_FILLED"):
                raise ValueError(f"只有 NEW/PARTIALLY_FILLED 可改单，当前 {order['status']}")
            before_status = order["status"]
            filled = float(order.get("filled_qty") or 0)
            before_order = {
                "price": order["price"],
                "sl": order.get("sl"),
                "tp": order.get("tp"),
                "qty": order["qty"],
                "filled_qty": filled,
                "reason": order.get("reason"),
            }
            inst = INSTRUMENTS[order["symbol"]]
            digits = int(inst["digits"])
            side = order["side"]
            price = float(data["price"]) if data.get("price") is not None else float(order["price"])
            sl = float(data["sl"]) if data.get("sl") is not None else order.get("sl")
            tp = float(data["tp"]) if data.get("tp") is not None else order.get("tp")
            qty = float(data["qty"]) if data.get("qty") is not None else float(order["qty"])
            if qty <= 0 or qty > float(inst.get("max_lot", 20)):
                raise ValueError("手数超出允许范围")
            if qty + 1e-9 < filled:
                raise ValueError(f"总手数不能小于已成交量 {filled}")
            if sl is not None and (
                (side == "buy" and sl >= price) or (side == "sell" and sl <= price)
            ):
                raise ValueError("止损方向错误")
            if tp is not None and (
                (side == "buy" and tp <= price) or (side == "sell" and tp >= price)
            ):
                raise ValueError("止盈方向错误")
            order["price"] = round(price, digits)
            order["sl"] = round(sl, digits) if sl is not None else None
            order["tp"] = round(tp, digits) if tp is not None else None
            order["qty"] = qty
            order["reason"] = data.get("reason") or "modify order"
            for position in self.positions:
                if position.get("order_id") == order_id:
                    position["sl"] = order.get("sl")
                    position["tp"] = order.get("tp")
            audit_id = self._audit(
                "ORDER_MODIFIED",
                order_id,
                f"{order['symbol']} 改单：价格 {order['price']} / SL {order['sl']} / TP {order['tp']} / 手数 {qty}",
                before=before_order,
                after={
                    "price": order["price"],
                    "sl": order.get("sl"),
                    "tp": order.get("tp"),
                    "qty": order["qty"],
                    "filled_qty": filled,
                    "remaining_qty": round(qty - filled, 4),
                    "reason": order.get("reason"),
                },
            )
            self._persist()
            if self.store:
                self.store.upsert_order(
                    order,
                    event={
                        "from": before_status,
                        "to": order["status"],
                        "detail": f"modify price={order['price']} qty={order['qty']}",
                    },
                    audit_id=audit_id,
                )
            return {"order": dict(order), "audit_id": audit_id}

    def close_position(
        self, position_id: str, reason: str = "manual close", qty: float | None = None
    ) -> dict[str, Any]:
        with self.lock:
            pos = next((p for p in self.positions if p["id"] == position_id), None)
            if not pos:
                raise KeyError(f"position not found: {position_id}")
            view = self._position_view(pos)
            if qty is not None:
                qty = float(qty)
                if qty < 0.01:
                    raise ValueError("平仓手数必须大于等于 0.01")
                if qty > float(pos["qty"]) + 1e-9:
                    raise ValueError("平仓手数不能超过持仓手数")
            if qty is None or qty >= float(pos["qty"]) - 1e-9:
                realized = view["pnl"]
                closed_qty = float(pos["qty"])
                self.balance += realized
                self._record_trade_result(realized)
                self.positions.remove(pos)
                audit_id = self._audit(
                    "POSITION_CLOSED",
                    position_id,
                    f"{view['symbol']} 平仓，实现盈亏 ${realized:,.2f}（{reason}）",
                    before={"position": view, "qty": closed_qty},
                    after={
                        "closed_qty": closed_qty,
                        "remaining_qty": 0.0,
                        "realized": _round(realized),
                        "balance": _round(self.balance),
                    },
                )
                self._persist()
                if self.store:
                    closed_at = _utc()
                    self.store.upsert_position(
                        pos, status="CLOSED", closed_at=closed_at, realized=realized
                    )
                    self.store.append_fill(
                        {
                            "id": f"FIL-{uuid.uuid4().hex[:12].upper()}",
                            "order_id": pos.get("order_id"),
                            "position_id": position_id,
                            "symbol": view["symbol"],
                            "side": view["side"],
                            "qty": closed_qty,
                            "price": view["current"],
                            "kind": "CLOSE",
                            "realized": _round(realized),
                            "slippage": 0.0,
                            "latency_ms": 0.0,
                            "ts": closed_at,
                            "audit_id": audit_id,
                        }
                    )
                return {
                    "closed": view,
                    "realized": _round(realized),
                    "remaining_qty": 0.0,
                    "partial": False,
                    "audit_id": audit_id,
                }

            ratio = qty / float(pos["qty"])
            realized = view["pnl"] * ratio
            before_qty = float(pos["qty"])
            self.balance += realized
            pos["qty"] = round(float(pos["qty"]) - qty, 4)
            closed = dict(view)
            closed["qty"] = qty
            closed["pnl"] = _round(realized)
            audit_id = self._audit(
                "POSITION_PARTIAL_CLOSE",
                position_id,
                f"{view['symbol']} 部分平仓 {qty}，实现盈亏 ${realized:,.2f}，剩余 {pos['qty']}",
                before={"position": view, "qty": before_qty},
                after={
                    "closed_qty": qty,
                    "remaining_qty": pos["qty"],
                    "realized": _round(realized),
                    "balance": _round(self.balance),
                },
            )
            self._persist()
            if self.store:
                closed_at = _utc()
                self.store.upsert_position(pos, status="OPEN", realized=realized)
                self.store.append_fill(
                    {
                        "id": f"FIL-{uuid.uuid4().hex[:12].upper()}",
                        "order_id": pos.get("order_id"),
                        "position_id": position_id,
                        "symbol": view["symbol"],
                        "side": view["side"],
                        "qty": qty,
                        "price": view["current"],
                        "kind": "PARTIAL_CLOSE",
                        "realized": _round(realized),
                        "slippage": 0.0,
                        "latency_ms": 0.0,
                        "ts": closed_at,
                        "audit_id": audit_id,
                    }
                )
            return {
                "closed": closed,
                "realized": _round(realized),
                "remaining_qty": pos["qty"],
                "partial": True,
                "audit_id": audit_id,
            }

    def flatten_all(self, reason: str = "flatten all") -> dict[str, Any]:
        with self.lock:
            closed_rows = [dict(p) for p in self.positions]
            views = [self._position_view(p) for p in self.positions]
            realized = sum(v["pnl"] for v in views)
            closed_ids = [v["id"] for v in views]
            self.balance += realized
            self.positions.clear()
            audit_id = self._audit(
                "FLATTEN_ALL",
                "portfolio",
                f"一键全平 {len(views)} 笔，实现盈亏 ${realized:,.2f}（{reason}）",
                before={"positions": closed_ids, "count": len(views)},
                after={
                    "closed": len(views),
                    "realized": _round(realized),
                    "balance": _round(self.balance),
                },
            )
            self._persist()
            if self.store:
                by_id = {v["id"]: v for v in views}
                closed_at = _utc()
                for pos in closed_rows:
                    view = by_id.get(pos["id"])
                    if not view:
                        continue
                    self.store.upsert_position(
                        pos, status="CLOSED", closed_at=closed_at, realized=view["pnl"]
                    )
                    self.store.append_fill(
                        {
                            "id": f"FIL-{uuid.uuid4().hex[:12].upper()}",
                            "order_id": pos.get("order_id"),
                            "position_id": pos["id"],
                            "symbol": pos["symbol"],
                            "side": pos["side"],
                            "qty": pos["qty"],
                            "price": view["current"],
                            "kind": "CLOSE",
                            "realized": _round(view["pnl"]),
                            "ts": closed_at,
                            "audit_id": audit_id,
                        }
                    )
            return {
                "closed": views,
                "count": len(views),
                "realized": _round(realized),
                "audit_id": audit_id,
            }

    def strategy_action(self, strategy_id: str, action: str) -> dict[str, Any]:
        with self.lock:
            strategy = next((s for s in self.strategies if s["id"] == strategy_id), None)
            if not strategy:
                raise KeyError(f"strategy not found: {strategy_id}")
            before_status = strategy["status"]
            before_positions = sum(1 for p in self.positions if p["strategy"] == strategy_id)
            closed = 0
            realized = 0.0
            closed_rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
            if action == "flatten":
                for pos in list(self.positions):
                    if pos["strategy"] == strategy_id:
                        view = self._position_view(pos)
                        realized += view["pnl"]
                        self.balance += view["pnl"]
                        self._record_trade_result(view["pnl"])
                        self.positions.remove(pos)
                        closed_rows.append((dict(pos), view))
                        closed += 1
            elif action in {"start", "pause", "stop"}:
                strategy["status"] = {"start": "running", "pause": "paused", "stop": "stopped"}[
                    action
                ]
            else:
                raise ValueError(f"unknown action: {action}")
            audit_id = self._audit(
                f"STRATEGY_{action.upper()}",
                strategy_id,
                f"{strategy['name']} → {strategy['status']}，平仓 {closed} 笔",
                before={"status": before_status, "positions": before_positions},
                after={
                    "status": strategy["status"],
                    "closed": closed,
                    "realized": _round(realized),
                    "positions": before_positions - closed,
                },
            )
            self._persist()
            if self.store:
                closed_at = _utc()
                for pos, view in closed_rows:
                    self.store.upsert_position(
                        pos, status="CLOSED", closed_at=closed_at, realized=view["pnl"]
                    )
                    self.store.append_fill(
                        {
                            "id": f"FIL-{uuid.uuid4().hex[:12].upper()}",
                            "order_id": pos.get("order_id"),
                            "position_id": pos["id"],
                            "symbol": pos["symbol"],
                            "side": pos["side"],
                            "qty": pos["qty"],
                            "price": view["current"],
                            "kind": "CLOSE",
                            "realized": _round(view["pnl"]),
                            "ts": closed_at,
                            "audit_id": audit_id,
                        }
                    )
            return {
                "strategy": dict(strategy),
                "closed": closed,
                "realized": _round(realized),
                "audit_id": audit_id,
            }

    def kill_switch(self, confirm: str, reason: str = "") -> dict[str, Any]:
        with self.lock:
            if confirm.strip().upper() != "KILL":
                raise ValueError("确认文本必须为 KILL")
            before = {
                "kill_active": self.kill_active,
                "open_positions": len(self.positions),
                "strategies": {s["id"]: s["status"] for s in self.strategies},
            }
            self.kill_active = True
            for strategy in self.strategies:
                strategy["status"] = "stopped"
            result = self.flatten_all("kill switch")
            self._add_alert(
                "P0",
                "Kill Switch 已触发",
                reason or "人工触发：停止策略并清空所有持仓",
                source="kill_switch",
            )
            self.risk_events.insert(
                0,
                {
                    "id": self._next_id("RE"),
                    "ts": _utc(),
                    "rule": "kill_switch",
                    "decision": "block",
                    "detail": reason or "manual kill switch",
                },
            )
            audit_id = self._audit(
                "KILL_SWITCH",
                "portfolio",
                reason or "manual kill switch",
                before=before,
                after={
                    "kill_active": self.kill_active,
                    "open_positions": len(self.positions),
                    "strategies": {s["id"]: s["status"] for s in self.strategies},
                    "closed": result["count"],
                },
            )
            self._persist()
            return {
                "kill_switch": True,
                "closed": result["count"],
                "realized": result["realized"],
                "audit_id": audit_id,
                "ts": _utc(),
            }

    def acknowledge_alert(self, alert_id: str) -> dict[str, Any]:
        with self.lock:
            alert = next((a for a in self.alerts if a["id"] == alert_id), None)
            if not alert:
                raise KeyError(f"alert not found: {alert_id}")
            alert["acknowledged"] = True
            alert["acknowledged_at"] = _utc()
            alert["acknowledged_by"] = ACTOR.get() or "demo.trader"
            audit_id = self._audit(
                "ALERT_ACK",
                alert_id,
                alert["title"],
                before={"acknowledged": False},
                after={
                    "acknowledged": True,
                    "level": alert.get("level"),
                    "acknowledged_by": alert["acknowledged_by"],
                    "delivery": alert.get("delivery"),
                },
            )
            self._persist()
            return {"alert": dict(alert), "audit_id": audit_id}

    def reset_demo(self) -> dict[str, Any]:
        with self.lock:
            before = {
                "positions": len(self.positions),
                "orders": len(self.orders),
                "kill_active": self.kill_active,
            }
            snapshot = self.reset()
            self._audit(
                "DEMO_RESET",
                "system",
                "演示数据已重置",
                before=before,
                after={
                    "positions": len(snapshot["positions"]),
                    "orders": len(snapshot["orders"]),
                    "kill_active": snapshot["risk"]["kill_switch"],
                },
            )
            self._persist()
            self._run_reconcile("reset")
            return self.snapshot()


STATE = TradingState()
