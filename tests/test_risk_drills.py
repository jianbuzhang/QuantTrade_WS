from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def test_risk_drill_scenarios(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "risk_drills.sqlite3"))
    overview = st.risk_drill_overview()
    ids = {item["id"] for item in overview["items"]}
    assert ids == {"extreme_move", "disconnect", "duplicate_signal"}

    for scenario in ("extreme_move", "disconnect", "duplicate_signal"):
        result = st.run_risk_drill(scenario, "risk", "自动测试")
        assert result["drill"]["status"] == "passed"
        assert result["drill"]["checks"]
        assert result["drill"]["runbook"]
    assert len(st.risk_drills) == 3
    assert st.risk_drill_overview()["passed"] == 3
    assert st.audit_query(limit=20, action="RISK_DRILL")["total"] >= 3


def test_risk_drill_api_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/risk/drills")
        assert response.status_code == 200
        assert response.json()["items"]
        assert client.post("/api/v1/risk/drills/extreme_move").status_code == 401
