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
