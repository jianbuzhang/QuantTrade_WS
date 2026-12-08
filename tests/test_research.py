from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server import data as data_platform
from server.main import app
from server.research import export_signals, research_summary


def patch_data_root(monkeypatch, tmp_path):
    root = tmp_path / "market"
    monkeypatch.setattr(data_platform, "DATA_ROOT", root)
    monkeypatch.setattr(data_platform, "CURATED_DIR", root / "curated")
    monkeypatch.setattr(data_platform, "COSTS_PATH", root / "costs" / "costs.parquet")
    monkeypatch.setattr(data_platform, "MANIFEST_PATH", root / "manifest.json")


def test_research_template_summary_and_export(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "M15", start, start + timedelta(days=1))

    summary = research_summary("XAUUSD", "M15", limit=200)
    assert summary["rows"] > 50
    assert "atr_mean" in summary["stats"]
    assert summary["regimes"]

    output = tmp_path / "signals.csv"
    result = export_signals("XAUUSD", "M15", output, limit=100)
    assert result["rows"] == 97
    assert output.exists()
    text = output.read_text(encoding="utf-8").splitlines()
    assert text[0].startswith("ts,close,signal,reason")
    assert len(text) == 98


def test_research_api_permissions(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "H1", start, start + timedelta(days=1))
    with TestClient(app) as client:
        assert client.get("/api/v1/research/summary?timeframe=H1").status_code == 200
        assert client.post("/api/v1/research/export").status_code == 401
