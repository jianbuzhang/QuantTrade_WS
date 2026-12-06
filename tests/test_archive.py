from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from server.archive import archive_day, archive_file, get_archive, list_archives, verify_archive
from server.main import app
from server.state import TradingState
from server.store import StateStore


def seeded_store(tmp_path) -> StateStore:
    store = StateStore(str(tmp_path / "archive.sqlite3"))
    for index in range(3):
        store.append_audit(
            {
                "id": f"AUD-ARCH-{index}",
                "ts": f"2026-12-01T00:00:0{index}+00:00",
                "actor": "trader",
                "ip": "127.0.0.1",
                "action": "ORDER_FILLED",
                "entity": f"ORD-{index}",
                "detail": f"archived {index}",
                "request_id": f"REQ-{index}",
                "before": None,
                "after": {"status": "FILLED"},
            }
        )
    return store


def test_archive_day_and_verify(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QT_ARCHIVE_DIR", str(tmp_path / "archives"))
    store = seeded_store(tmp_path)
    manifest = archive_day(store, "2026-12-01", "risk")
    assert manifest["count"] == 3
    assert manifest["first_seq"] == 1 and manifest["last_seq"] == 3
    assert archive_file("2026-12-01").exists()
    assert get_archive("2026-12-01")["sha256"] == manifest["sha256"]

    result = verify_archive(store, "2026-12-01")
    assert result["ok"] is True and result["count"] == 3
    assert list_archives()[0]["date"] == "2026-12-01"

    path = archive_file("2026-12-01")
    path.write_text(path.read_text(encoding="utf-8") + "{}\n", encoding="utf-8")
    tampered = verify_archive(store, "2026-12-01")
    assert tampered["ok"] is False
    assert "hash" in tampered["reason"]


def test_manifest_tamper_detected(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QT_ARCHIVE_DIR", str(tmp_path / "archives"))
    store = seeded_store(tmp_path)
    archive_day(store, "2026-12-01", "risk")
    manifest_path = tmp_path / "archives" / "audit-2026-12-01.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["count"] = 99
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = verify_archive(store, "2026-12-01")
    assert result["ok"] is False
    assert "signature" in result["reason"]


def test_empty_day_rejected(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QT_ARCHIVE_DIR", str(tmp_path / "archives"))
    store = StateStore(str(tmp_path / "empty.sqlite3"))
    try:
        archive_day(store, "2020-01-01")
        raise AssertionError("empty archive should fail")
    except ValueError as exc:
        assert "没有可归档" in str(exc)


def test_daily_summary_and_schema(tmp_path) -> None:
    db = tmp_path / "daily.sqlite3"
    st = TradingState(db_path=str(db))
    quote = st.quotes["XAUUSD"]
    st.place(
        {
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": 0.1,
            "type": "market",
            "sl": round(quote["ask"] - 5, 2),
            "tp": round(quote["ask"] + 10, 2),
            "client_order_id": "DAILY-1",
        }
    )
    today = datetime.now(UTC).date().isoformat()
    summary = st.ledger_daily(today)
    assert summary["schema_version"] == 2
    assert summary["orders_created"] >= 1
    assert summary["orders_filled"] >= 1
    assert summary["fills"] >= 1
    assert summary["positions_opened"] >= 1
    assert st.ledger_schema()["schema_version"] == 2


def api_login(client: TestClient, username: str) -> tuple[str, str]:
    challenge = client.post(
        "/api/v1/auth/login", json={"username": username, "password": "demo1234"}
    ).json()
    code = client.get(f"/api/v1/auth/totp-preview?username={username}").json()["code"]
    session = client.post(
        "/api/v1/auth/totp", json={"pre_token": challenge["pre_token"], "code": code}
    ).json()
    return session["token"], code


def test_archive_api(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QT_ARCHIVE_DIR", str(tmp_path / "api-archives"))
    with TestClient(app) as client:
        token, code = api_login(client, "risk")
        client.post(
            "/api/v1/auth/unlock", json={"code": code}, headers={"Authorization": f"Bearer {token}"}
        )
        today = datetime.now(UTC).date().isoformat()
        created = client.post(
            f"/api/v1/audit/archive?date={today}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["manifest"]["count"] >= 1

        listed = client.get("/api/v1/audit/archives", headers={"Authorization": f"Bearer {token}"})
        assert listed.status_code == 200
        assert any(item["date"] == today for item in listed.json()["items"])

        verified = client.get(
            f"/api/v1/audit/archives/{today}/verify",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert verified.status_code == 200 and verified.json()["ok"] is True

        download = client.get(
            f"/api/v1/audit/archives/{today}/download",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert download.status_code == 200
        assert download.headers["content-type"].startswith("application/x-ndjson")
        assert b"AUD-" in download.content

        denied = client.post(
            f"/api/v1/audit/archive?date={today}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert denied.status_code == 201  # idempotent re-archive by risk
