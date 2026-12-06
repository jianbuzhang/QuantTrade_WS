from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def fresh(tmp_path) -> tuple[TradingState, str]:
    path = str(tmp_path / "reconcile.sqlite3")
    return TradingState(db_path=path), path


def test_startup_reconciliation_passes_for_fresh_state(tmp_path) -> None:
    st, _ = fresh(tmp_path)
    result = st.last_reconcile or {}
    assert result["ok"] is True
    assert result["source"] == "startup"
    assert result["audit_ok"] is True
    assert result["schema_version"] == 2
    assert result["diffs"] == []
    assert st.ledger_verify()["ok"] is True


def test_ledger_tamper_is_detected_and_blocks_orders(tmp_path) -> None:
    st, path = fresh(tmp_path)
    order_id = st.orders[0]["id"]
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE trade_orders SET filled_qty = 9.99 WHERE id = ?",
            (order_id,),
        )

    result = st.run_reconcile("manual")
    assert result["ok"] is False
    assert any(diff["type"] in ("order_mismatch", "fill_qty_mismatch") for diff in result["diffs"])
    assert st.reconcile_ok is False

    alert = next(a for a in st.alerts if a["title"].startswith("对账差异"))
    assert alert["level"] == "P1"
    assert any(e["rule"] == "reconciliation" for e in st.risk_events)
    assert st.audit_query(limit=10, action="RECONCILE")["total"] >= 1

    preview = st.preview(
        {
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": 0.1,
            "type": "market",
            "sl": round(st.quotes["XAUUSD"]["ask"] - 5, 2),
            "tp": round(st.quotes["XAUUSD"]["ask"] + 10, 2),
        }
    )
    assert preview["ok"] is False
    assert any(c["rule"] == "reconciliation" and not c["ok"] for c in preview["checks"])


def test_reconcile_never_auto_repairs(tmp_path) -> None:
    st, path = fresh(tmp_path)
    position_id = st.positions[0]["id"]
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM trade_positions WHERE id = ?", (position_id,))
    result = st.run_reconcile("manual")
    assert result["ok"] is False
    with sqlite3.connect(path) as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) FROM trade_positions WHERE id = ?", (position_id,)
        ).fetchone()[0]
    assert remaining == 0
    assert st.positions  # snapshot untouched; no blind re-insert


def test_restart_detects_tamper_and_reset_recovers(tmp_path) -> None:
    st, path = fresh(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE trade_orders SET status = 'CANCELED' WHERE id = ?", (st.orders[0]["id"],)
        )

    restarted = TradingState(db_path=path)
    assert restarted.reconcile_ok is False
    assert restarted.last_reconcile["ok"] is False

    restarted.reset_demo()
    assert restarted.reconcile_ok is True
    assert restarted.last_reconcile["ok"] is True
    assert restarted.ledger_verify()["ok"] is True


def test_reconcile_api() -> None:
    with TestClient(app) as client:
        current = client.get("/api/v1/reconcile")
        assert current.status_code == 200
        assert current.json()["ok"] is True
        assert "checked_at" in current.json()
