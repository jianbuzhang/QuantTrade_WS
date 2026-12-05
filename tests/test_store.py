from __future__ import annotations

import json

from server.store import StateStore


def test_store_roundtrip_and_stats(tmp_path) -> None:
    path = tmp_path / "state.sqlite3"
    store = StateStore(str(path))
    assert store.load() is None
    store.save({"balance": 100000, "positions": [{"id": "P1"}]})
    loaded = store.load()
    assert loaded["balance"] == 100000
    stats = store.stats()
    assert stats["mode"] == "sqlite"
    assert stats["persisted"] is True
    assert stats["size_bytes"] > 0
    assert stats["updated_at"]

    store.save({"balance": 101000, "positions": []})
    assert store.load()["balance"] == 101000

    store.clear()
    assert store.load() is None


def test_store_handles_invalid_payload(tmp_path) -> None:
    path = tmp_path / "state.sqlite3"
    store = StateStore(str(path))
    with store._connect() as conn:  # noqa: SLF001 - test-only corruption
        conn.execute(
            "INSERT INTO state (id, payload, updated_at) VALUES (1, ?, 'x')",
            ("not-json",),
        )
    assert store.load() is None


def test_audit_append_query_and_pagination(tmp_path) -> None:
    store = StateStore(str(tmp_path / "audit.sqlite3"))
    for i in range(5):
        store.append_audit(
            {
                "id": f"AUD-{i}",
                "ts": f"2026-12-06T00:00:0{i}+00:00",
                "actor": "tester",
                "action": "ORDER_FILLED" if i % 2 == 0 else "STRATEGY_PAUSE",
                "entity": f"E-{i}",
                "detail": f"detail {i}",
                "request_id": f"REQ-{i}",
            }
        )
    assert store.audit_count() == 5
    store.append_audit(
        {
            "id": "AUD-0",
            "ts": "2026-12-06T00:00:00+00:00",
            "actor": "tester",
            "action": "ORDER_FILLED",
            "entity": "E-0",
            "detail": "duplicate",
            "request_id": "REQ-0",
        }
    )
    assert store.audit_count() == 5

    page = store.query_audit(limit=2, offset=0, action="ORDER")
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert page["items"][0]["action"] == "ORDER_FILLED"

    page2 = store.query_audit(limit=2, offset=2, action="ORDER")
    assert len(page2["items"]) == 1

    search = store.query_audit(limit=10, q="detail 3")
    assert search["total"] == 1
    assert search["items"][0]["id"] == "AUD-3"
