"""Prometheus metrics for the BFF.

HTTP/realtime metrics are always available. Business gauges (account, risk,
execution quality, market, OMS, audit, reconciliation) are refreshed from the
state on each scrape. The console remains usable without Prometheus; the
``/metrics`` endpoint is only consumed by the optional monitoring stack.
"""

from __future__ import annotations

from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from .config import APP_VERSION

HTTP_REQUESTS = Counter(
    "qt_http_requests_total",
    "HTTP requests by method, route and status.",
    ["method", "route", "status"],
)

HTTP_LATENCY = Histogram(
    "qt_http_request_seconds",
    "HTTP request latency by method and route.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

REALTIME_SEQ = Gauge("qt_realtime_seq", "Latest realtime hub frame sequence.")
REALTIME_CLIENTS = Gauge("qt_realtime_clients", "Current realtime subscribers.")
REALTIME_BACKPRESSURE = Gauge(
    "qt_realtime_backpressure_total",
    "Number of slow-consumer resync events since process start.",
)

BUILD_INFO = Gauge(
    "qt_build_info",
    "Build information (always 1).",
    ["version", "env"],
)

ACCOUNT_BALANCE = Gauge("qt_account_balance_usd", "Account balance in USD.")
ACCOUNT_EQUITY = Gauge("qt_account_equity_usd", "Account equity in USD.")
ACCOUNT_MARGIN_USED = Gauge("qt_account_margin_used_usd", "Used margin in USD.")
ACCOUNT_FREE_MARGIN = Gauge("qt_account_free_margin_usd", "Free margin in USD.")
ACCOUNT_MARGIN_LEVEL = Gauge("qt_account_margin_level_pct", "Margin level in percent.")
ACCOUNT_FLOATING_PNL = Gauge("qt_account_floating_pnl_usd", "Floating PnL in USD.")
ACCOUNT_DAY_PNL = Gauge("qt_account_day_pnl_usd", "Day PnL in USD.")
GROSS_EXPOSURE = Gauge("qt_gross_exposure_usd", "Gross notional exposure in USD.")
ACCOUNT_SYNC_OK = Gauge("qt_account_sync_ok", "1 when broker/local account drift <= 1%.")
ACCOUNT_SYNC_DRIFT = Gauge("qt_account_sync_drift_pct", "Max account drift in percent.")

RISK_USED = Gauge("qt_risk_used_pct", "Overall risk usage in percent.")
RISK_BUCKET = Gauge("qt_risk_bucket_pct", "Correlation bucket usage in percent.")
OPEN_POSITIONS = Gauge("qt_open_positions", "Number of open positions.")
OPEN_ORDERS = Gauge("qt_open_orders", "Number of working orders.")
KILL_SWITCH = Gauge("qt_kill_switch_active", "1 when Kill Switch is active.")

SPREAD = Gauge("qt_market_spread_pips", "Current spread in pips by symbol.", ["symbol"])
TICK_AGE = Gauge("qt_market_tick_age_seconds", "Market tick age in seconds.")
GATEWAY_HEARTBEAT = Gauge("qt_gateway_heartbeat_ms", "Gateway heartbeat latency in ms.")
ORDER_LATENCY_P50 = Gauge("qt_order_latency_p50_ms", "Order latency P50 in ms.")
ORDER_LATENCY_P99 = Gauge("qt_order_latency_p99_ms", "Order latency P99 in ms.")

EXECUTION_SUBMITTED = Gauge("qt_orders_submitted_today", "Orders submitted today.")
EXECUTION_FILLED = Gauge("qt_orders_filled_today", "Orders filled today.")
EXECUTION_REJECTED = Gauge("qt_orders_rejected_today", "Orders rejected today.")
EXECUTION_REJECT_RATE = Gauge("qt_execution_reject_rate_pct", "Reject rate in percent.")
EXECUTION_FILL_RATE = Gauge("qt_execution_fill_rate_pct", "Fill rate in percent.")
EXECUTION_SLIPPAGE = Gauge("qt_execution_avg_slippage_pips", "Average slippage in pips.")
EXECUTION_LATENCY_P50 = Gauge("qt_execution_latency_p50_ms", "Execution P50 latency in ms.")
EXECUTION_LATENCY_P95 = Gauge("qt_execution_latency_p95_ms", "Execution P95 latency in ms.")

OMS_COVERAGE = Gauge("qt_oms_replay_coverage_pct", "Orders with complete replay coverage.")
OMS_REPLAYABLE = Gauge("qt_oms_replayable_orders", "Orders fully replayable.")
OMS_INCOMPLETE = Gauge("qt_oms_incomplete_orders", "Orders with replay gaps.")

AUDIT_CHAIN_OK = Gauge("qt_audit_chain_ok", "1 when the audit hash chain verifies.")
AUDIT_EVENTS = Gauge("qt_audit_events_total", "Audit events in the current chain.")
RECONCILE_OK = Gauge("qt_reconcile_ok", "1 when snapshot/ledger/audit reconcile passes.")
RECONCILE_DIFFS = Gauge("qt_reconcile_diffs", "Number of reconciliation differences.")

ALERTS_UNACK = Gauge("qt_alerts_unacknowledged", "Unacknowledged alerts.")
ALERT_DELIVERIES = Gauge("qt_alert_deliveries_total", "Alert delivery receipts.")
ALERT_FAILURES = Gauge("qt_alert_delivery_failures_total", "Failed alert deliveries.")
ALERT_ESCALATIONS = Gauge("qt_alert_escalations_total", "Escalated alert deliveries.")
RUNBOOK_COVERAGE = Gauge("qt_runbook_coverage_pct", "Active P0/P1 alerts with a matched runbook.")
RUNBOOK_DRILLS = Gauge("qt_runbook_drills_total", "Recorded runbook drills.")


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def metrics_payload(hub: object | None = None, state: Any | None = None) -> tuple[bytes, str]:
    if hub is not None:
        REALTIME_SEQ.set(int(getattr(hub, "seq", 0)))
        REALTIME_CLIENTS.set(len(getattr(hub, "subscribers", ())))
        REALTIME_BACKPRESSURE.set(int(getattr(hub, "stats", {}).get("backpressure", 0)))

    if state is not None:
        snapshot = state.metrics_snapshot()
        account = snapshot.get("account", {})
        risk = snapshot.get("risk", {})
        usage = risk.get("usage", {})
        connectivity = snapshot.get("connectivity", {})
        sync = snapshot.get("account_sync", {})
        execution = snapshot.get("execution", {})
        oms = snapshot.get("oms", {})
        audit = snapshot.get("audit", {})
        reconcile = snapshot.get("reconcile", {})
        alerts = snapshot.get("alerts", {})
        runbooks = snapshot.get("runbooks", {})

        BUILD_INFO.labels(version=APP_VERSION, env="SIM").set(1)
        ACCOUNT_BALANCE.set(_num(account.get("balance")))
        ACCOUNT_EQUITY.set(_num(account.get("equity")))
        ACCOUNT_MARGIN_USED.set(_num(account.get("margin_used")))
        ACCOUNT_FREE_MARGIN.set(_num(account.get("free_margin")))
        ACCOUNT_MARGIN_LEVEL.set(_num(account.get("margin_level")))
        ACCOUNT_FLOATING_PNL.set(_num(account.get("floating_pnl")))
        ACCOUNT_DAY_PNL.set(_num(account.get("day_pnl")))
        GROSS_EXPOSURE.set(_num(snapshot.get("gross_exposure")))
        ACCOUNT_SYNC_OK.set(1 if sync.get("ok") else 0)
        ACCOUNT_SYNC_DRIFT.set(_num(sync.get("drift_pct")))

        RISK_USED.set(_num(usage.get("risk_used_pct")))
        RISK_BUCKET.set(_num(usage.get("risk_bucket_pct")))
        OPEN_POSITIONS.set(_num(snapshot.get("open_positions")))
        OPEN_ORDERS.set(_num(snapshot.get("open_orders")))
        KILL_SWITCH.set(1 if snapshot.get("kill_switch") else 0)

        for symbol, spread in snapshot.get("spreads", {}).items():
            SPREAD.labels(symbol=symbol).set(_num(spread))
        TICK_AGE.set(_num(connectivity.get("tick_age_s")))
        GATEWAY_HEARTBEAT.set(_num(connectivity.get("heartbeat_ms")))
        ORDER_LATENCY_P50.set(_num(connectivity.get("order_latency_p50")))
        ORDER_LATENCY_P99.set(_num(connectivity.get("order_latency_p99")))

        EXECUTION_SUBMITTED.set(_num(execution.get("orders_submitted")))
        EXECUTION_FILLED.set(_num(execution.get("orders_filled")))
        EXECUTION_REJECTED.set(_num(execution.get("orders_rejected")))
        EXECUTION_REJECT_RATE.set(_num(execution.get("reject_rate_pct")))
        EXECUTION_FILL_RATE.set(_num(execution.get("fill_rate_pct")))
        EXECUTION_SLIPPAGE.set(_num(execution.get("avg_slippage_pips")))
        EXECUTION_LATENCY_P50.set(_num(execution.get("p50_latency_ms")))
        EXECUTION_LATENCY_P95.set(_num(execution.get("p95_latency_ms")))

        OMS_COVERAGE.set(_num(oms.get("coverage_pct")))
        OMS_REPLAYABLE.set(_num(oms.get("replayable")))
        OMS_INCOMPLETE.set(_num(oms.get("incomplete")))

        AUDIT_CHAIN_OK.set(1 if audit.get("ok") else 0)
        AUDIT_EVENTS.set(_num(audit.get("total")))
        RECONCILE_OK.set(1 if reconcile.get("ok") else 0)
        RECONCILE_DIFFS.set(len(reconcile.get("diffs", [])))

        ALERTS_UNACK.set(_num(alerts.get("unacknowledged")))
        ALERT_DELIVERIES.set(_num(alerts.get("deliveries")))
        ALERT_FAILURES.set(_num(alerts.get("failures")))
        ALERT_ESCALATIONS.set(_num(alerts.get("escalations")))

        p0 = _num(runbooks.get("levels", {}).get("P0", {}).get("coverage_pct"), 100)
        p1 = _num(runbooks.get("levels", {}).get("P1", {}).get("coverage_pct"), 100)
        RUNBOOK_COVERAGE.set(min(p0, p1))
        RUNBOOK_DRILLS.set(_num(runbooks.get("drills")))

    return generate_latest(), CONTENT_TYPE_LATEST
