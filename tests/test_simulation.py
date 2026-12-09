from __future__ import annotations

from fastapi.testclient import TestClient

from server import simulation
from server.main import app


def patch_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(simulation, "SIM_ROOT", tmp_path / "simulation")
    monkeypatch.setattr(simulation, "RUN_PATH", tmp_path / "simulation" / "run.json")
    monkeypatch.setattr(
        simulation, "CHECKPOINT_PATH", tmp_path / "simulation" / "checkpoints.jsonl"
    )


def payload(ok: bool = True) -> dict:
    return {
        "heartbeat_ms": 12 if ok else 500,
        "tick_age_s": 0.4 if ok else 10,
        "reconcile_ok": ok,
        "sync_ok": ok,
        "audit_ok": ok,
        "audit_head": 100,
        "unacknowledged": 0 if ok else 2,
        "kill_switch": False,
    }


def test_simulation_run_and_checkpoint(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    run = simulation.start_run(28, "risk")
    assert run["planned_days"] == 28
    status = simulation.status(payload())
    assert status["status"] == "running"
    assert status["inspection"]["ok"] is True
    checkpoint = simulation.record_checkpoint(payload(), "risk", "daily")
    assert checkpoint["ok"] is True
    assert simulation.checkpoint_count() == 1
    assert simulation.status(payload(False))["inspection"]["ok"] is False


def test_simulation_api_permissions() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/simulation/status").status_code == 200
        assert client.post("/api/v1/simulation/start").status_code == 401
        assert client.post("/api/v1/simulation/checkpoint").status_code == 401
