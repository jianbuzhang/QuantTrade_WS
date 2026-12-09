from __future__ import annotations

from fastapi.testclient import TestClient

from server import risk_register
from server.main import app


def patch_paths(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(risk_register, "REGISTER_ROOT", tmp_path / "risk_register")
    monkeypatch.setattr(risk_register, "ENTRIES_PATH", tmp_path / "risk_register" / "entries.json")


def test_risk_register_create_and_summary(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    entry = risk_register.create_entry(
        "2026-W50",
        "模拟盘 4 周运行未完成",
        "risk.lead",
        "risk.demo",
        likelihood=5,
        impact=4,
        category="acceptance",
        mitigation="按日写入检查点",
        review_date="2000-01-01",
    )
    assert entry["score"] == 20
    assert entry["level"] == "critical"
    summary = risk_register.summary()
    assert summary["open"] == 1
    assert summary["critical_open"] == 1
    assert summary["overdue_reviews"] == 1
    assert summary["ok"] is False


def test_risk_register_status_and_validation(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    entry = risk_register.create_entry("2026-W50", "Docker 未验证", "eng", "risk", 3, 3)
    closed = risk_register.update_status(entry["id"], "closed", "已由 CI 覆盖", "risk")
    assert closed["status"] == "closed"
    assert closed["history"][0]["reason"] == "已由 CI 覆盖"
    for kwargs in (
        {"week": "2026-50", "title": "x", "owner": "o"},
        {"week": "2026-W50", "title": "", "owner": "o"},
        {"week": "2026-W50", "title": "x", "owner": "o", "likelihood": 6},
    ):
        try:
            risk_register.create_entry(actor="risk", **kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid entry accepted: {kwargs}")
    try:
        risk_register.update_status(entry["id"], "closed", "", "risk")
    except ValueError as exc:
        assert "reason" in str(exc)
    else:
        raise AssertionError("close without reason must fail")


def test_risk_register_api_permissions() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/risk/register").status_code == 200
        assert (
            client.post(
                "/api/v1/risk/register",
                json={"week": "2026-W50", "title": "x", "owner": "o"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/risk/register/RR-NOPE/status",
                json={"status": "closed", "reason": "x"},
            ).status_code
            == 401
        )
