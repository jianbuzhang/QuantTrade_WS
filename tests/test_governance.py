from __future__ import annotations

from fastapi.testclient import TestClient

from server.governance import board, load_tasks
from server.main import app


def test_task_parser_matches_source_of_truth() -> None:
    tasks = load_tasks()
    assert len(tasks) == 124
    ids = [task["id"] for task in tasks]
    assert len(ids) == len(set(ids))
    by_id = {task["id"]: task for task in tasks}
    assert by_id["T0.1"]["impl"] == "done"
    assert by_id["T12.3"]["impl"] == "done"
    assert by_id["T10.2"]["impl"] == "partial"
    assert by_id["T12.4"]["impl"] == "done"
    assert by_id["T13.4"]["impl"] == "todo"


def test_governance_board_aggregates_status_risk_and_adr() -> None:
    result = board()
    assert result["ok"] is True
    assert result["tasks"]["total"] == 124
    assert result["tasks"]["done"] + result["tasks"]["partial"] + result["tasks"]["todo"] == 124
    assert any(item["id"] == "T10.2" for item in result["partials"])
    assert result["adrs"]
    assert result["release"]["version"].startswith("v")
    assert "risks" in result and "open" in result["risks"]


def test_governance_api_is_public() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/governance/board")
        assert response.status_code == 200
        assert response.json()["tasks"]["total"] == 124
