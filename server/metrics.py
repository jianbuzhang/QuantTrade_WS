"""Prometheus metrics for the BFF.

Kept intentionally small: request count/latency by method and route, plus
realtime hub gauges. The console remains usable without Prometheus; the
``/metrics`` endpoint is only consumed by the optional monitoring stack.
"""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS = Counter(
    "qt_http_requests_total",
    "HTTP requests by method, route and status.",
    ["method", "route", "status"],
)

HTTP_LATENCY = Histogram(
    "qt_http_request_seconds",
    "HTTP request latency by method and route.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

REALTIME_SEQ = Gauge("qt_realtime_seq", "Latest realtime hub frame sequence.")
REALTIME_CLIENTS = Gauge("qt_realtime_clients", "Current realtime subscribers.")
REALTIME_BACKPRESSURE = Gauge(
    "qt_realtime_backpressure_total",
    "Number of slow-consumer resync events since process start.",
)


def metrics_payload(hub: object | None = None) -> tuple[bytes, str]:
    if hub is not None:
        REALTIME_SEQ.set(int(getattr(hub, "seq", 0)))
        REALTIME_CLIENTS.set(len(getattr(hub, "subscribers", ())))
        REALTIME_BACKPRESSURE.set(int(getattr(hub, "stats", {}).get("backpressure", 0)))
    return generate_latest(), CONTENT_TYPE_LATEST
