from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server import data as data_platform
from server.data import audit_frame, generate_bars, load_bars, market_calendar, write_cost_table
from server.main import app


def patch_data_root(monkeypatch, tmp_path):
    root = tmp_path / "market"
    monkeypatch.setattr(data_platform, "DATA_ROOT", root)
    monkeypatch.setattr(data_platform, "CURATED_DIR", root / "curated")
    monkeypatch.setattr(data_platform, "COSTS_PATH", root / "costs" / "costs.parquet")
    monkeypatch.setattr(data_platform, "MANIFEST_PATH", root / "manifest.json")
    return root


def test_generate_parquet_manifest_and_load(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    end = start + timedelta(days=1)
    entry = data_platform.generate_and_store("EURUSD", "M1", start, end)
    assert entry["rows"] > 100
    assert entry["sha256"]
    assert entry["path"].endswith(".parquet")

    manifest = data_platform.manifest()
    assert manifest["bar_datasets"] == 1
    assert manifest["datasets"][0]["symbol"] == "EURUSD"

    loaded = load_bars("EURUSD", "M1", limit=10, columns=["ts", "close", "spread"])
    assert loaded["rows"] == 10
    assert loaded["columns"] == ["ts", "close", "spread"]
    assert loaded["manifest_version"] == manifest["version"]


def test_quality_audit_clean_and_bad(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    entry = data_platform.generate_and_store("XAUUSD", "M15", start, start + timedelta(days=2))
    assert entry["rows"] > 10
    audit = data_platform.quality_audit("XAUUSD", "M15")
    assert audit["ok"] is True
    assert audit["issues"] == []

    bad = generate_bars("XAUUSD", "M15", start, start + timedelta(hours=4))
    bad.loc[0, "high"] = bad.loc[0, "low"] - 1
    bad.loc[1, "spread"] = -1
    result = audit_frame(bad)
    assert result["ok"] is False
    assert "invalid_ohlc" in result["issues"]
    assert "negative_spread" in result["issues"]


def test_calendar_and_costs(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    calendar = market_calendar("2026-12-04", "2026-12-07")
    assert calendar["timezone"] == "UTC"
    assert [item["open"] for item in calendar["days"]] == [True, False, False, True]
    assert data_platform.is_market_open(datetime(2026, 12, 5, tzinfo=UTC)) is False

    entry = write_cost_table()
    assert entry["rows"] == 4
    costs = data_platform.load_costs()
    assert set(costs["symbols"]) == {"XAUUSD", "EURUSD", "GBPUSD", "AUDUSD"}
    xau = next(item for item in costs["data"] if item["symbol"] == "XAUUSD")
    assert xau["commission_per_lot_round_trip"] > 0


def test_cross_source_validation(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "M15", start, start + timedelta(days=1))
    report = data_platform.cross_source_audit("XAUUSD", "M15")
    assert report["ok"] is True
    assert report["matched"] > 10
    primary = data_platform.load_frame("XAUUSD", "M15")
    bad = data_platform.simulate_secondary(primary)
    bad["close"] = bad["close"] * 1.01
    failed = data_platform.cross_validate(primary, bad)
    assert failed["ok"] is False
    assert "price_deviation" in failed["issues"]


def test_data_ci_report(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    start = datetime(2026, 12, 7, tzinfo=UTC)
    data_platform.generate_and_store("XAUUSD", "H1", start, start + timedelta(days=1))
    data_platform.write_cost_table()
    report = data_platform.run_data_ci(write_report=True)
    assert report["ok"] is True
    assert report["manifest_version"] >= 1
    assert report["datasets"]
    assert report["report_path"].endswith("data-ci-latest.json")
    assert all(item["ok"] for item in report["checks"])


def test_data_api_permissions(tmp_path, monkeypatch) -> None:
    patch_data_root(monkeypatch, tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/v1/data/manifest").status_code == 200
        assert (
            client.get("/api/v1/data/calendar?start=2026-12-07&end=2026-12-08").status_code == 200
        )
        assert client.post("/api/v1/data/generate").status_code == 401
        assert client.post("/api/v1/data/costs/rebuild").status_code == 401
