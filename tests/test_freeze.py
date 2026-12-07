from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.config import APP_VERSION
from server.main import app
from server.state import TradingState


def test_freeze_status_and_manifest(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "freeze.sqlite3"))
    status = st.deployment_freeze_status()
    assert status["version"] == APP_VERSION
    assert status["env"] == "SIM"
    assert status["configs"]["risk.yaml"] != "missing"
    assert status["strategies"]
    assert status["checks"]
    assert status["ready"] is True


def test_freeze_deployment_writes_manifest(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QT_FREEZE_DIR", str(tmp_path / "freeze-out"))
    st = TradingState(db_path=str(tmp_path / "freeze_write.sqlite3"))
    result = st.freeze_deployment("risk")
    assert result["manifest"]["ready"] is True
    path = result["freeze"]["path"]
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    assert payload["kind"] == "simulation-freeze"
    assert payload["git_commit"]
    assert st.last_freeze is not None
    assert st.audit_query(limit=10, action="DEPLOYMENT_FROZEN")["total"] >= 1


def test_freeze_api_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/deployment/freeze")
        assert response.status_code == 200
        assert "checks" in response.json()
        assert client.post("/api/v1/deployment/freeze").status_code == 401
