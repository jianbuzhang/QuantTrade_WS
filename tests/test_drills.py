from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def test_disaster_scenarios_run_and_audit(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "drills.sqlite3"))
    overview = st.disaster_overview()
    ids = {item["id"] for item in overview["items"]}
    assert ids == {"process_restart", "network_partition", "disk_full", "mt5_crash"}

    for scenario in ("process_restart", "network_partition", "disk_full", "mt5_crash"):
        result = st.run_disaster_drill(scenario, "risk", "自动测试")
        assert result["drill"]["scenario"] == scenario
        assert result["drill"]["status"] == "passed"
        assert result["drill"]["checks"]
        assert result["drill"]["runbook"]
    assert len(st.disaster_drills) == 4
    assert st.audit_query(limit=20, action="DISASTER_DRILL")["total"] >= 4
    assert st.disaster_overview()["passed"] == 4


def test_disaster_drill_api_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/drills")
        assert response.status_code == 200
        assert response.json()["items"]
        assert client.post("/api/v1/drills/process_restart").status_code == 401
