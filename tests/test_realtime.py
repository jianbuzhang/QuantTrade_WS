from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient

from server.main import app
from server.realtime import RealtimeHub, diff_snapshots, sse_message
from server.state import TradingState


class StubState:
    """Minimal state double: snapshots are produced from a mutable dict."""

    def __init__(self, snapshot: dict) -> None:
        self.snapshot_data = snapshot

    def snapshot(self) -> dict:
        return self.snapshot_data


def sample(seq: int = 0, price: float = 2600.0) -> dict:
    return {
        "meta": {"server_time": "2026-12-06T00:00:00+00:00", "revision": seq, "uptime_s": seq},
        "account": {"equity": 100_000, "floating_pnl": price - 2600},
        "quotes": {"XAUUSD": {"bid": price}},
        "positions": [],
        "orders": [],
        "strategies": [],
        "risk": {},
        "connectivity": {"heartbeat_ms": 12},
        "alerts": [],
        "audit": [],
        "risk_events": [],
        "system": {},
        "equity_curve": [],
    }


def test_diff_only_reports_changed_sections() -> None:
    before = sample(1, 2600.0)
    after = sample(2, 2601.0)
    changed, data = diff_snapshots(before, after)
    assert "quotes" in changed and "account" in changed
    assert "audit" not in changed and "orders" not in changed
    assert data["quotes"]["XAUUSD"]["bid"] == 2601.0
    assert data["meta"]["revision"] == 2

    unchanged_changed, unchanged_data = diff_snapshots(before, sample(1, 2600.0))
    assert unchanged_changed == []
    assert unchanged_data == {}


def test_hub_emits_sequence_and_history_replay() -> None:
    hub = RealtimeHub(StubState(sample(0)), interval=10)
    hub._ingest(initial=True)
    assert hub.seq == 0

    hub.state.snapshot_data = sample(1, 2601.0)
    frame = hub.poll_once()
    assert frame is not None and frame["type"] == "delta" and frame["seq"] == 1
    assert "quotes" in frame["changed"]

    hub.state.snapshot_data = sample(2, 2602.0)
    hub.poll_once()
    assert hub.seq == 2

    replay = hub.frames_since(1)
    assert [f["seq"] for f in replay] == [2]

    # A gap older than the retained history falls back to a full snapshot.
    hub.history.clear()
    fallback = hub.frames_since(0)
    assert len(fallback) == 1 and fallback[0]["type"] == "snapshot"
    assert fallback[0]["data"]["quotes"]["XAUUSD"]["bid"] == 2602.0


def test_hub_backpressure_resyncs_slow_client() -> None:
    hub = RealtimeHub(StubState(sample(0)), interval=10, queue_size=2)
    hub._ingest(initial=True)
    hub.state.snapshot_data = sample(1, 2601.0)
    hub.poll_once()

    initial, queue = hub.subscribe(None)
    assert initial and initial[0]["type"] == "snapshot"
    for _ in range(6):
        hub._broadcast(
            {"type": "delta", "seq": 99, "revision": 1, "ts": 0, "changed": [], "data": {}}
        )
    dropped = [queue.get_nowait() for _ in range(queue.qsize())]
    assert dropped[0]["type"] == "snapshot"
    assert queue.qsize() == 0
    assert hub.stats["backpressure"] > 0
    hub.unsubscribe(queue)


def test_state_revision_increments_on_mutation() -> None:
    state = TradingState(persist=False)
    before = state.snapshot()["meta"]["revision"]
    state.reset()
    after = state.snapshot()["meta"]["revision"]
    assert after > before


def test_sse_frame_format_contains_id_and_data() -> None:
    message = sse_message(
        {"type": "delta", "seq": 7, "revision": 3, "ts": 0, "changed": [], "data": {}}
    )
    assert message.startswith("id: 7\n")
    payload = json.loads(message.split("data: ", 1)[1].strip())
    assert payload["type"] == "delta" and payload["seq"] == 7


def test_websocket_snapshot_ping_and_resync() -> None:
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            first = websocket.receive_json()
            assert first["type"] == "snapshot"
            assert first["seq"] >= 0
            assert "account" in first["data"] and "quotes" in first["data"]

            websocket.send_json({"action": "ping", "ts": 123456})
            pong = None
            for _ in range(20):
                message = websocket.receive_json()
                if message["type"] == "pong":
                    pong = message
                    break
            assert pong is not None and pong["echo"] == 123456
            assert pong["seq"] >= 0

            websocket.send_json({"action": "resync", "since": first["seq"]})
            reply = websocket.receive_json()
            while reply["type"] not in ("snapshot", "delta", "noop", "pong", "hello"):
                reply = websocket.receive_json()
            assert reply["type"] in ("snapshot", "delta")

        info = client.get("/api/v1/realtime")
        assert info.status_code == 200
        body = info.json()
        assert body["transport"] == "ws+sse"
        assert body["interval_ms"] <= 1000


def test_asyncio_queue_is_available_for_subscriptions() -> None:
    # Guards against accidentally constructing the queue outside a running loop.
    hub = RealtimeHub(StubState(sample(0)), interval=10)

    async def scenario() -> None:
        initial, queue = hub.subscribe(None)
        assert isinstance(queue, asyncio.Queue)
        assert initial[0]["type"] == "snapshot"
        hub.unsubscribe(queue)

    asyncio.run(scenario())
