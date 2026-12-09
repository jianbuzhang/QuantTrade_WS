from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server import backtest_store, strategy_freeze
from server import data as data_platform
from server.main import app


def patch_roots(monkeypatch, tmp_path):
    root = tmp_path / "market"
    monkeypatch.setattr(data_platform, "DATA_ROOT", root)
    monkeypatch.setattr(data_platform, "CURATED_DIR", root / "curated")
    monkeypatch.setattr(data_platform, "COSTS_PATH", root / "costs" / "costs.parquet")
    monkeypatch.setattr(data_platform, "MANIFEST_PATH", root / "manifest.json")
    monkeypatch.setattr(backtest_store, "BACKTEST_ROOT", tmp_path / "backtests")
    monkeypatch.setattr(strategy_freeze, "FREEZE_ROOT", tmp_path / "freeze")


def test_strategy_freeze_manifest_and_write(tmp_path, monkeypatch) -> None:
    patch_roots(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "H1", start, start + timedelta(days=3))
    backtest_store.run_backtest("XAUUSD", "H1", limit=100)
    manifest = strategy_freeze.strategy_freeze_manifest()
    assert manifest["ready"] is True
    assert {item["id"] for item in manifest["strategies"]} == {
        "ema_cross",
        "s1_trend_breakout",
        "s2_london_orb",
        "s3_mean_reversion",
        "s4_gold_regime",
        "s5_cointegration",
    }
    assert manifest["code_hashes"]["server/strategy.py"] != "missing"
    result = strategy_freeze.freeze_strategies("risk")
    assert result["manifest"]["version"] == "v1.0"
    assert (tmp_path / "freeze" / "strategy-v1.0.json").exists()


def test_strategy_freeze_api_permissions() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/strategies/freeze").status_code == 200
        assert client.post("/api/v1/strategies/freeze").status_code == 401
