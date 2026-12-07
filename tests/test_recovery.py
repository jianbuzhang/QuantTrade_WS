from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def order(st: TradingState) -> dict:
    quote = st.quotes["XAUUSD"]
    return {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
        "client_order_id": "RECOVERY-1",
    }


def test_recovery_check_and_restart(tmp_path) -> None:
    db = str(tmp_path / "recovery.sqlite3")
    st = TradingState(db_path=db)
    st.place(order(st))
    check = st.recovery_check("manual")
    assert check["ok"] is True
    assert check["within_target"] is True
    assert check["target_seconds"] == 300
    assert check["counts"]["orders"] >= 4
    assert all(item["ok"] for item in check["checks"])

    restarted = TradingState(db_path=db)
    assert restarted.last_recovery is not None
    assert restarted.last_recovery["ok"] is True
    assert restarted.last_recovery["within_target"] is True
    assert len(restarted.orders) == check["counts"]["orders"]
    assert restarted.audit_query(limit=5)["total"] >= 1


def test_recovery_api() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/recovery")
        assert response.status_code == 200
        body = response.json()
        assert {"ok", "checks", "target_seconds", "within_target"} <= set(body)
        assert client.post("/api/v1/recovery/check").status_code == 401
