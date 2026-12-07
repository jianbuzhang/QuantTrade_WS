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
    }


def test_daily_loss_breaker_blocks_and_resets(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "breaker.sqlite3"))
    with st.lock:
        st.day_start_equity = 200_000.0
    result = st.evaluate_breakers()
    assert result["active"] is True
    assert result["checks"]["daily_loss"] is True
    assert any(alert["title"] == "账户级熔断" for alert in st.alerts)
    assert any(event["rule"] == "circuit_breaker" for event in st.risk_events)
    assert st.audit_query(limit=10, action="RISK_BREAKER")["total"] >= 1

    preview = st.preview(order(st))
    assert preview["ok"] is False
    assert any(
        check["rule"] == "circuit_breaker" and not check["ok"] for check in preview["checks"]
    )

    reset = st.reset_breakers("risk", "测试复位")
    assert reset["ok"] is True
    assert st.risk_breaker_view()["active"] is False
    assert st.audit_query(limit=10, action="RISK_BREAKER_RESET")["total"] >= 1


def test_consecutive_loss_breaker(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "breaker_loss.sqlite3"))
    st.consecutive_losses = 3
    result = st.evaluate_breakers()
    assert result["checks"]["consecutive_losses"] is True
    assert result["active"] is True


def test_breakers_api_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/risk/breakers")
        assert response.status_code == 200
        assert "active" in response.json()
        assert client.post("/api/v1/risk/breakers/reset").status_code == 401
