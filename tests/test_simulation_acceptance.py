from __future__ import annotations

from fastapi.testclient import TestClient

from server import simulation_acceptance
from server.main import app


def inputs(ok: bool = True) -> dict:
    return {
        "simulation": {
            "status": "completed" if ok else "running",
            "completed": ok,
            "progress_pct": 100 if ok else 42,
            "run": {"checkpoints": 28 if ok else 5, "planned_days": 28},
        },
        "execution": {"ok": ok, "slippage_ratio": 1.1, "fill_rate_ratio": 0.95, "actual": {}},
        "cost": {
            "ok": ok,
            "threshold_pct": 20,
            "max_deviation_pct": 8.5 if ok else 31.0,
            "failed": [] if ok else ["slippage"],
            "measured": 2,
        },
        "alerts": {
            "ok": ok,
            "reviewed": 3 if ok else 1,
            "minimum_reviews": 3,
            "sla_compliance_pct": 100 if ok else 0,
            "critical_total": 1,
            "critical_reviewed": 1 if ok else 0,
        },
        "freeze": {
            "ready": ok,
            "version": "v1.0",
            "strategies": [{}, {}, {}, {}],
            "data_manifest_version": 10,
        },
    }


def test_acceptance_go_and_no_go() -> None:
    go = simulation_acceptance.build_report(**inputs(True))
    assert go["decision"] == "GO"
    assert go["summary"]["passed"] == go["summary"]["gates"]
    assert go["signature"]["required_roles"] == ["risk", "approver"]

    no_go = simulation_acceptance.build_report(**inputs(False))
    assert no_go["decision"] == "NO-GO"
    assert no_go["summary"]["blocked"] >= 1
    assert any("模拟盘" in item for item in no_go["blockers"])


def test_acceptance_signature_requires_two_roles(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(simulation_acceptance, "ACCEPTANCE_ROOT", tmp_path / "acceptance")
    monkeypatch.setattr(
        simulation_acceptance, "SIGNATURE_PATH", tmp_path / "acceptance" / "signatures.jsonl"
    )
    report = simulation_acceptance.build_report(**inputs(False))
    path = simulation_acceptance.save_report(report)
    assert path.endswith(f"{report['report_id']}.json")
    assert simulation_acceptance.load_report(report["report_id"])["decision"] == "NO-GO"
    try:
        simulation_acceptance.sign_report(report, "risk.demo", "risk", "APPROVED", "", "NO")
    except ValueError as exc:
        assert "SIGN" in str(exc)
    else:
        raise AssertionError("confirm must be SIGN")

    first = simulation_acceptance.sign_report(
        report, "risk.demo", "risk", "APPROVED", "已核对阻断项", "SIGN"
    )
    assert first["report"]["signature"]["fully_signed"] is False
    second = simulation_acceptance.sign_report(
        report, "approver.demo", "approver", "REJECTED", "NO-GO 需继续运行", "SIGN"
    )
    assert second["report"]["signature"]["fully_signed"] is True
    assert len(second["report"]["signature"]["signatures"]) == 2
    assert (tmp_path / "acceptance" / f"{report['report_id']}.json").exists()


def test_acceptance_api_permissions() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/simulation/acceptance").status_code == 200
        assert (
            client.post("/api/v1/simulation/acceptance/sign", json={"confirm": "SIGN"}).status_code
            == 401
        )
