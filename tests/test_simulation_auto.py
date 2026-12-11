from __future__ import annotations

from datetime import datetime, timedelta

from server import simulation


def patch_paths(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(simulation, "SIM_ROOT", tmp_path / "simulation")
    monkeypatch.setattr(simulation, "RUN_PATH", tmp_path / "simulation" / "run.json")
    monkeypatch.setattr(
        simulation, "CHECKPOINT_PATH", tmp_path / "simulation" / "checkpoints.jsonl"
    )


def payload() -> dict:
    return {
        "heartbeat_ms": 10,
        "tick_age_s": 0.2,
        "reconcile_ok": True,
        "sync_ok": True,
        "audit_ok": True,
        "audit_head": 10,
        "unacknowledged": 0,
        "kill_switch": False,
    }


def test_auto_tick_is_daily_idempotent(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    run = simulation.start_run(28, "risk")
    now = datetime.fromisoformat(run["started_at"])
    first = simulation.auto_tick(payload(), "auto", now)
    assert first["recorded"] is True
    assert first["checkpoint"]["source"] == "auto"
    second = simulation.auto_tick(payload(), "auto", now)
    assert second["recorded"] is False
    assert second["reason"] == "already_recorded_today"
    progress = simulation.daily_progress(now)
    assert progress["expected_days"] == 1
    assert progress["missing_count"] == 0
    assert progress["streak"] == 1


def test_daily_progress_reports_missing_days(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    run = simulation.start_run(28, "risk")
    start = datetime.fromisoformat(run["started_at"])
    simulation.auto_tick(payload(), "auto", start)
    later = start + timedelta(days=3)
    progress = simulation.daily_progress(later)
    assert progress["expected_days"] == 4
    assert progress["missing_count"] == 3
    assert progress["ok"] is False


def test_auto_status_reads_env(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    simulation.start_run(28, "risk")
    monkeypatch.setenv("QT_SIM_AUTORUN", "1")
    monkeypatch.setenv("QT_SIM_TICK_SECONDS", "30")
    status = simulation.auto_status()
    assert status["enabled"] is True
    assert status["tick_seconds"] == 30
    assert status["run_id"]
