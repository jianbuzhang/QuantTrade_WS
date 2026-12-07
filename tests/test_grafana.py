from __future__ import annotations

import json
from pathlib import Path

DASHBOARD = Path("deploy/grafana/dashboards/qt-console.json")


def test_grafana_dashboard_covers_trading_risk_execution() -> None:
    data = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    titles = {panel["title"] for panel in data["panels"]}
    assert "Account equity" in titles
    assert "Execution quality" in titles
    assert "OMS replay coverage" in titles
    assert "Alerts & delivery" in titles
    assert data["uid"] == "qt-console-bff"
    assert data["version"] >= 2

    exprs = " ".join(
        target["expr"] for panel in data["panels"] for target in panel.get("targets", [])
    )
    for metric in (
        "qt_account_equity_usd",
        "qt_account_free_margin_usd",
        "qt_risk_used_pct",
        "qt_execution_reject_rate_pct",
        "qt_execution_fill_rate_pct",
        "qt_market_spread_pips",
        "qt_oms_replay_coverage_pct",
        "qt_alert_delivery_failures_total",
        "qt_runbook_coverage_pct",
        "qt_audit_chain_ok",
        "qt_reconcile_ok",
    ):
        assert metric in exprs, metric
