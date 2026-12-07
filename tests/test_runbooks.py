from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def test_runbook_catalog_covers_p0_and_p1(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "runbooks.sqlite3"))
    overview = st.runbook_overview()
    ids = {item["id"] for item in overview["items"]}
    assert "RB-P0-GENERIC" in ids
    assert "RB-P1-GENERIC" in ids
    for item in overview["items"]:
        assert item["steps"]
        assert item.get("rollback")
        assert item.get("escalation")

    coverage = st.runbook_coverage()
    assert coverage["ok"] is True
    assert coverage["levels"]["P0"]["coverage_pct"] == 100.0
    assert coverage["levels"]["P1"]["coverage_pct"] == 100.0


def test_alert_matches_specific_runbook(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "runbook_match.sqlite3"))
    alert = st._add_alert(
        "P0",
        "Kill Switch 已触发",
        "测试 Kill Switch",
        source="kill_switch",
    )
    result = st.alert_runbook(alert["id"])
    assert result["runbook"]["id"] == "RB-P0-KILL"
    assert result["runbook"]["owner"] == "risk-on-call"
    assert any("Kill Switch" in step["action"] for step in result["runbook"]["steps"])


def test_runbook_drill_is_recorded_and_audited(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "runbook_drill.sqlite3"))
    result = st.runbook_drill("RB-P1-ACCOUNT", "桌面演练", "risk")
    assert result["drill"]["status"] == "passed"
    assert result["drill"]["runbook_id"] == "RB-P1-ACCOUNT"
    assert result["drill"]["steps"] >= 1
    assert st.runbook_drills[0]["id"] == result["drill"]["id"]
    assert st.audit_query(limit=10, action="RUNBOOK_DRILL")["total"] >= 1
    assert st.runbook_coverage()["drills"] >= 1


def test_runbook_api_and_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/runbooks")
        assert response.status_code == 200
        body = response.json()
        assert body["items"] and "coverage" in body

        coverage = client.get("/api/v1/runbooks/coverage")
        assert coverage.status_code == 200
        assert coverage.json()["levels"]["P0"]["coverage_pct"] == 100.0

        assert client.post("/api/v1/runbooks/RB-P0-KILL/drill").status_code == 401
        missing = client.get("/api/v1/alerts/ALT-NOT-FOUND/runbook")
        assert missing.status_code == 404
