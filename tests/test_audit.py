from __future__ import annotations

import json
import sqlite3

from fastapi.testclient import TestClient

from server.auditctx import ACTOR, CLIENT_IP, REQUEST_ID
from server.main import app
from server.state import TradingState
from server.store import GENESIS_HASH, StateStore


def append(store: StateStore, i: int, **overrides) -> dict:
    entry = {
        "id": f"AUD-{i}",
        "ts": f"2026-12-06T00:00:0{i}+00:00",
        "actor": "trader",
        "ip": "127.0.0.1",
        "action": "ORDER_FILLED",
        "entity": f"ORD-{i}",
        "detail": f"order {i}",
        "request_id": f"REQ-{i}",
        "before": {"status": "NEW"},
        "after": {"status": "FILLED", "price": 2648.5 + i},
    }
    entry.update(overrides)
    return store.append_audit(entry)


def test_hash_chain_and_verify(tmp_path) -> None:
    store = StateStore(str(tmp_path / "chain.sqlite3"))
    first = append(store, 1)
    second = append(store, 2)
    third = append(store, 3)

    assert first["seq"] == 1 and first["prev_hash"] == GENESIS_HASH
    assert second["seq"] == 2 and second["prev_hash"] == first["hash"]
    assert third["seq"] == 3 and third["prev_hash"] == second["hash"]
    assert len({first["hash"], second["hash"], third["hash"]}) == 3

    result = store.verify_audit()
    assert result["ok"] is True
    assert result["checked"] == 3
    assert result["head_seq"] == 3
    assert result["head_hash"] == third["hash"]


def test_tampering_breaks_chain(tmp_path) -> None:
    path = tmp_path / "tamper.sqlite3"
    store = StateStore(str(path))
    append(store, 1)
    append(store, 2)
    append(store, 3)

    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE audit_events SET detail = 'changed' WHERE id = 'AUD-2'")

    result = store.verify_audit()
    assert result["ok"] is False
    assert result["broken_at"] == "AUD-2"
    assert result["checked"] == 1
    assert result["reason"] == "hash mismatch"


def test_before_after_replay_and_export(tmp_path) -> None:
    store = StateStore(str(tmp_path / "replay.sqlite3"))
    append(store, 1)
    append(store, 2)
    append(
        store, 3, entity="ORD-2", action="POSITION_CLOSED", before={"qty": 0.2}, after={"qty": 0.0}
    )

    page = store.query_audit(limit=10)
    newest = page["items"][0]
    assert newest["ip"] == "127.0.0.1"
    assert newest["before"] == {"qty": 0.2}
    assert newest["after"] == {"qty": 0.0}
    assert newest["hash"] and newest["prev_hash"]

    timeline = store.replay_audit(entity="ORD-2")
    assert timeline["total"] == 2
    assert [item["action"] for item in timeline["items"]] == ["ORDER_FILLED", "POSITION_CLOSED"]

    detail = store.audit_detail(newest["id"])
    assert detail["seq"] == 3

    csv_text = store.export_audit()
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("seq,id,ts,actor,ip")
    assert "AUD-3" in csv_text and newest["hash"] in csv_text


def test_legacy_rows_are_chained_on_open(tmp_path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE audit_events ("
            "id TEXT PRIMARY KEY, ts TEXT NOT NULL, actor TEXT, action TEXT, "
            "entity TEXT, detail TEXT, request_id TEXT)"
        )
        conn.execute(
            "INSERT INTO audit_events VALUES "
            "('AUD-OLD-1', '2026-12-05T00:00:00+00:00', 'demo', 'SESSION_START', 'system', 'old', 'REQ-OLD')"
        )
        conn.execute(
            "INSERT INTO audit_events VALUES "
            "('AUD-OLD-2', '2026-12-05T00:00:01+00:00', 'demo', 'SNAPSHOT', 'system', 'older', 'REQ-OLD')"
        )

    store = StateStore(str(path))
    assert store.audit_count() == 2
    result = store.verify_audit()
    assert result["ok"] is True and result["checked"] == 2
    items = store.query_audit(limit=10)["items"]
    assert {item["seq"] for item in items} == {1, 2}
    assert all(item["hash"] and item["prev_hash"] for item in items)


def test_state_audit_uses_request_context() -> None:
    state = TradingState(persist=False)
    actor_token = ACTOR.set("risk.demo")
    ip_token = CLIENT_IP.set("10.1.2.3")
    request_token = REQUEST_ID.set("REQ-CONTEXT")
    try:
        state._audit("TEST_EVENT", "E-1", "context check", before={"x": 1}, after={"x": 2})
    finally:
        ACTOR.reset(actor_token)
        CLIENT_IP.reset(ip_token)
        REQUEST_ID.reset(request_token)

    entry = state.audit[0]
    assert entry["actor"] == "risk.demo"
    assert entry["ip"] == "10.1.2.3"
    assert entry["request_id"] == "REQ-CONTEXT"
    assert entry["before"] == {"x": 1} and entry["after"] == {"x": 2}


def test_audit_api_endpoints() -> None:
    with TestClient(app) as client:
        verify = client.get("/api/v1/audit/verify")
        assert verify.status_code == 200
        body = verify.json()
        assert body["ok"] is True
        assert body["checked"] >= 1
        assert body["head_hash"]

        listing = client.get("/api/v1/audit?limit=1")
        assert listing.status_code == 200
        item = listing.json()["items"][0]

        detail = client.get(f"/api/v1/audit/{item['id']}")
        assert detail.status_code == 200
        assert detail.json()["id"] == item["id"]

        replay = client.get("/api/v1/audit/replay", params={"action": "SESSION"})
        assert replay.status_code == 200
        assert isinstance(replay.json()["items"], list)

        export = client.get("/api/v1/audit/export")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("text/csv")
        assert "seq,id,ts,actor,ip" in export.content.decode("utf-8-sig")

        missing = client.get("/api/v1/audit/DOES-NOT-EXIST")
        assert missing.status_code == 404


def test_duplicate_append_is_idempotent(tmp_path) -> None:
    store = StateStore(str(tmp_path / "dupe.sqlite3"))
    first = append(store, 1)
    again = append(store, 1, detail="duplicate")
    assert store.audit_count() == 1
    assert again["hash"] == first["hash"]
    assert json.loads(json.dumps(again["after"])) == {"status": "FILLED", "price": 2649.5}
