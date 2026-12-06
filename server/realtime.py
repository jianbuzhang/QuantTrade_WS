"""Realtime fan-out hub: snapshot + delta + sequence over WebSocket and SSE.

Design notes
------------
- A single background task samples ``STATE.snapshot()`` every ``interval``
  seconds (default 0.5s) so market data latency stays below one second.
- A full snapshot is sent when a client connects. Subsequent changes are sent
  as deltas: only the top-level sections that actually changed.
- Every delta carries a monotonically increasing ``seq``. A short in-memory
  history allows a reconnecting client to replay missed frames ("补帧").
- Slow consumers are protected by a bounded queue. When the queue is full the
  stale deltas are dropped and replaced with a fresh snapshot, so a slow client
  resynchronises instead of falling further behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from typing import Any

# Top-level snapshot sections that participate in delta diffing. ``meta`` is
# always included in a delta because server_time/uptime are live values.
DELTA_SECTIONS = (
    "account",
    "quotes",
    "positions",
    "orders",
    "strategies",
    "risk",
    "connectivity",
    "alerts",
    "audit",
    "risk_events",
    "system",
    "approvals",
    "equity_curve",
)

_META_KEYS = ("server_time", "revision", "version", "mode", "uptime_s", "source")


def diff_snapshots(
    previous: dict[str, Any] | None, current: dict[str, Any]
) -> tuple[list[str], dict[str, Any]]:
    """Return the changed sections and a delta payload between two snapshots."""
    if previous is None:
        return list(DELTA_SECTIONS), dict(current)
    changed: list[str] = []
    data: dict[str, Any] = {}
    for key in DELTA_SECTIONS:
        if key not in current:
            continue
        if previous.get(key) != current.get(key):
            changed.append(key)
            data[key] = current[key]
    if not changed:
        return [], {}
    meta = current.get("meta", {})
    data["meta"] = {k: meta.get(k) for k in _META_KEYS if k in meta}
    return changed, data


def encode_frame(frame: dict[str, Any]) -> str:
    return json.dumps(frame, ensure_ascii=False, separators=(",", ":"))


def sse_message(frame: dict[str, Any]) -> str:
    """Format a frame as a default SSE message with an ``id`` for replay."""
    return f"id: {frame['seq']}\ndata: {encode_frame(frame)}\n\n"


class RealtimeHub:
    def __init__(
        self,
        state: Any,
        interval: float = 0.5,
        history: int = 600,
        queue_size: int = 32,
    ) -> None:
        self.state = state
        self.interval = max(0.1, float(interval))
        self.history: deque[dict[str, Any]] = deque(maxlen=max(1, int(history)))
        self.queue_size = max(1, int(queue_size))
        self.seq = 0
        self.revision = 0
        self.latest: dict[str, Any] | None = None
        self.subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.stats = {
            "started_at": time.time(),
            "frames": 0,
            "deltas": 0,
            "snapshots": 0,
            "backpressure": 0,
            "clients": 0,
        }
        self._task: asyncio.Task[None] | None = None
        self._ingest(initial=True)

    # ----------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._ingest(initial=True)
        self._task = asyncio.create_task(self._run(), name="qt-realtime-hub")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for queue in list(self.subscribers):
            self._offer(queue, self.snapshot_frame())
        self.subscribers.clear()

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                frame = self._ingest()
            except Exception:  # never let a transient snapshot error kill the hub
                continue
            if frame is not None:
                self._broadcast(frame)

    # ----------------------------------------------------------------- ingestion
    def _ingest(self, initial: bool = False) -> dict[str, Any] | None:
        snapshot = self.state.snapshot()
        if initial or self.latest is None:
            self.latest = snapshot
            self.revision = int(snapshot.get("meta", {}).get("revision", 0))
            return None
        changed, data = diff_snapshots(self.latest, snapshot)
        self.latest = snapshot
        self.revision = int(snapshot.get("meta", {}).get("revision", 0))
        if not changed:
            return None
        self.seq += 1
        frame = {
            "type": "delta",
            "seq": self.seq,
            "revision": self.revision,
            "ts": time.time(),
            "changed": changed,
            "data": data,
        }
        self.history.append(frame)
        self.stats["frames"] += 1
        self.stats["deltas"] += 1
        return frame

    def poll_once(self) -> dict[str, Any] | None:
        """Ingest and broadcast one frame now (used by tests and manual ticks)."""
        frame = self._ingest()
        if frame is not None:
            self._broadcast(frame)
        return frame

    # ----------------------------------------------------------------- publishing
    def snapshot_frame(self) -> dict[str, Any]:
        self.stats["snapshots"] += 1
        return {
            "type": "snapshot",
            "seq": self.seq,
            "revision": self.revision,
            "ts": time.time(),
            "data": self.latest,
        }

    def frames_since(self, since: int | None) -> list[dict[str, Any]]:
        """Resolve a resume request into either replay deltas or a snapshot."""
        if since is None or since == self.seq:
            return [] if since == self.seq else [self.snapshot_frame()]
        if since < self.seq and self.history:
            pending = [frame for frame in self.history if frame["seq"] > since]
            if pending and pending[0]["seq"] == since + 1:
                return pending
        return [self.snapshot_frame()]

    def subscribe(
        self, since: int | None = None
    ) -> tuple[list[dict[str, Any]], asyncio.Queue[dict[str, Any]]]:
        initial = self.frames_since(since)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self.queue_size)
        self.subscribers.add(queue)
        self.stats["clients"] = len(self.subscribers)
        return initial, queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.subscribers.discard(queue)
        self.stats["clients"] = len(self.subscribers)

    def _offer(self, queue: asyncio.Queue[dict[str, Any]], frame: dict[str, Any]) -> None:
        try:
            queue.put_nowait(frame)
        except asyncio.QueueFull:
            # Backpressure: the client is too slow. Drop stale frames and hand
            # it a snapshot so it can resynchronise at the next delta.
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(self.snapshot_frame())
            self.stats["backpressure"] += 1

    def _broadcast(self, frame: dict[str, Any]) -> None:
        for queue in list(self.subscribers):
            self._offer(queue, frame)

    # ----------------------------------------------------------------- observability
    def info(self) -> dict[str, Any]:
        return {
            "transport": "ws+sse",
            "interval_ms": int(self.interval * 1000),
            "seq": self.seq,
            "revision": self.revision,
            "clients": len(self.subscribers),
            "history": len(self.history),
            "frames": self.stats["frames"],
            "deltas": self.stats["deltas"],
            "snapshots": self.stats["snapshots"],
            "backpressure": self.stats["backpressure"],
            "uptime_s": int(time.time() - self.stats["started_at"]),
        }
