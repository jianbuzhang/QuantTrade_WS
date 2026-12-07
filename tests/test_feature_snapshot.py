from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server import data as data_platform
from server.features import feature_overview, load_feature_snapshot, write_feature_snapshot
from server.main import app


def patch_data_root(monkeypatch, tmp_path):
    root = tmp_path / "market"
    monkeypatch.setattr(data_platform, "DATA_ROOT", root)
    monkeypatch.setattr(data_platform, "CURATED_DIR", root / "curated")
    monkeypatch.setattr(data_platform, "COSTS_PATH", root / "costs" / "costs.parquet")
    monkeypatch.setattr(data_platform, "MANIFEST_PATH", root / "manifest.json")


def test_feature_snapshot_reproducible(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "M15", start, start + timedelta(days=1))

    first = write_feature_snapshot("XAUUSD", "M15")
    second = write_feature_snapshot("XAUUSD", "M15")
    assert first["rows"] == second["rows"]
    assert first["params_hash"] == second["params_hash"]
    assert first["input_manifest_version"] >= 1
    assert first["sha256"] == second["sha256"]  # identical feature data => reproducible file

    loaded = load_feature_snapshot("XAUUSD", "M15", limit=20)
    assert loaded["rows"] == 20
    assert "rsi" in loaded["columns"]
    assert loaded["feature_manifest_version"] >= 2

    overview = feature_overview()
    assert overview["datasets"] == 2
    assert overview["spec"]["params"]["atr_period"] == 14


def test_feature_snapshot_api_permissions(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "H1", start, start + timedelta(days=2))
    with TestClient(app) as client:
        assert client.get("/api/v1/features/spec").status_code == 200
        assert client.get("/api/v1/features/overview").status_code == 200
        assert client.post("/api/v1/features/build").status_code == 401
