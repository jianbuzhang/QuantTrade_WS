from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server import backtest_store
from server import data as data_platform
from server.main import app


def patch_roots(monkeypatch, tmp_path):
    root = tmp_path / "market"
    monkeypatch.setattr(data_platform, "DATA_ROOT", root)
    monkeypatch.setattr(data_platform, "CURATED_DIR", root / "curated")
    monkeypatch.setattr(data_platform, "COSTS_PATH", root / "costs" / "costs.parquet")
    monkeypatch.setattr(data_platform, "MANIFEST_PATH", root / "manifest.json")
    monkeypatch.setattr(backtest_store, "BACKTEST_ROOT", tmp_path / "backtests")


def test_backtest_run_storage_and_reproducibility(tmp_path, monkeypatch) -> None:
    patch_roots(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "H1", start, start + timedelta(days=3))
    first = backtest_store.run_backtest("XAUUSD", "H1", limit=60)
    second = backtest_store.run_backtest("XAUUSD", "H1", limit=60)
    assert first["run_id"] != second["run_id"]
    assert first["metrics"]["total_return_pct"] == second["metrics"]["total_return_pct"]
    assert first["data_manifest_version"] >= 1
    assert first["git_commit"]
    assert first["event_counts"]["bar"] == first["bars"]

    runs = backtest_store.list_runs()["runs"]
    assert len(runs) == 2
    loaded = backtest_store.load_run(first["run_id"])
    assert loaded is not None and loaded["run_id"] == first["run_id"]


def test_backtest_api_permissions(tmp_path, monkeypatch) -> None:
    patch_roots(monkeypatch, tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/v1/backtest/runs").status_code == 200
        assert client.post("/api/v1/backtest/run").status_code == 401
