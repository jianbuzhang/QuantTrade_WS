from __future__ import annotations

from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from server import data as data_platform
from server import import_data
from server.main import app


def patch_roots(monkeypatch, tmp_path) -> Path:
    root = tmp_path / "market"
    monkeypatch.setattr(data_platform, "DATA_ROOT", root)
    monkeypatch.setattr(data_platform, "CURATED_DIR", root / "curated")
    monkeypatch.setattr(data_platform, "COSTS_PATH", root / "costs" / "costs.parquet")
    monkeypatch.setattr(data_platform, "MANIFEST_PATH", root / "manifest.json")
    import_root = tmp_path / "import"
    import_root.mkdir()
    monkeypatch.setattr(import_data, "IMPORT_ROOT", import_root)
    return import_root


def write_csv(path: Path, rows: int = 10, duplicate: bool = False, bad: bool = False) -> None:
    start = pd.Timestamp("2026-12-07T00:00:00Z")
    frame = pd.DataFrame(
        {
            "timestamp": [
                (start + pd.Timedelta(minutes=15 * index)).isoformat() for index in range(rows)
            ],
            "open": [1.08] * rows,
            "high": [1.0805] * rows,
            "low": [1.0795] * rows,
            "close": [1.0802] * rows,
            "volume": [100] * rows,
        }
    )
    if duplicate:
        frame.loc[1, "timestamp"] = frame.loc[0, "timestamp"]
    if bad:
        frame.loc[0, "high"] = 1.0
    frame.to_csv(path, index=False)


def test_csv_import_writes_manifest(tmp_path, monkeypatch) -> None:
    import_root = patch_roots(monkeypatch, tmp_path)
    write_csv(import_root / "EURUSD.csv")
    result = import_data.import_csv("EURUSD.csv", "EURUSD", "M15")
    assert result["ok"] is True
    assert result["rows"] == 10
    assert result["dataset"]["source"] == "csv_import"
    manifest = data_platform.manifest()
    assert manifest["bar_datasets"] == 1
    loaded = data_platform.load_frame("EURUSD", "M15")
    assert len(loaded) == 10


def test_csv_import_rejects_duplicate_bad_ohlc_and_traversal(tmp_path, monkeypatch) -> None:
    import_root = patch_roots(monkeypatch, tmp_path)
    write_csv(import_root / "dup.csv", duplicate=True)
    write_csv(import_root / "bad.csv", bad=True)
    for name, message in (("dup.csv", "重复"), ("bad.csv", "OHLC")):
        try:
            import_data.import_csv(name, "EURUSD", "M15")
        except ValueError as exc:
            assert message in str(exc)
        else:
            raise AssertionError(f"{name} accepted")
    try:
        import_data.import_csv("../outside.csv", "EURUSD", "M15")
    except ValueError as exc:
        assert "data/import" in str(exc)
    else:
        raise AssertionError("path traversal accepted")


def test_csv_import_api_requires_auth(tmp_path, monkeypatch) -> None:
    patch_roots(monkeypatch, tmp_path)
    with TestClient(app) as client:
        response = client.post("/api/v1/data/import/csv?path=EURUSD.csv")
        assert response.status_code == 401
