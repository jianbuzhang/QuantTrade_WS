from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def order(st: TradingState, **overrides) -> dict:
    quote = st.quotes["XAUUSD"]
    payload = {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
    }
    payload.update(overrides)
    return payload


def test_risk_decision_is_recorded_and_replayable(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "risk_audit.sqlite3"))
    preview = st.preview(order(st, sl=None))
    assert preview["ok"] is False
    assert preview["decision_id"]
    assert preview["audit_id"]

    detail = st.risk_decision_detail(preview["decision_id"])
    assert detail is not None
    assert detail["ok"] is False
    assert detail["input"]["sl"] is None
    assert any(not check["ok"] for check in detail["checks"])

    summary = st.risk_decision_summary()
    assert summary["total"] >= 1
    assert summary["rejected"] >= 1
    assert summary["recent"]

    replay = st.replay_risk_decision(preview["decision_id"])
    assert replay["original"]["id"] == preview["decision_id"]
    assert replay["same_result"] is True
    assert replay["diffs"] == []
    assert st.audit_query(limit=10, action="RISK_CHECK")["total"] >= 1


def test_risk_decision_api_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/risk/decisions")
        assert response.status_code == 200
        assert {"items", "total"} <= set(response.json())
        missing = client.get("/api/v1/risk/decisions/RSK-NOT-FOUND")
        assert missing.status_code == 404
        assert client.post("/api/v1/risk/decisions/RSK-NOT-FOUND/replay").status_code == 401
