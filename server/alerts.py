"""Alert channels, delivery receipts and escalation policy (T9.4).

The in-app console channel is always available. Webhook delivery is optional
and only attempted when ``QT_ALERT_WEBHOOK`` is configured; otherwise the
delivery is explicitly reported as ``skipped`` rather than pretending success.
Email is a placeholder for a future SMTP adapter.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from .config import CONFIG_DIR, ROOT
from .logs import log_event

CONFIG_PATH = CONFIG_DIR / "alerts.yaml"

DEFAULT_CONFIG: dict[str, Any] = {
    "channels": {
        "console": {"type": "in_app", "enabled": True},
        "webhook": {"type": "webhook", "enabled": True, "url_env": "QT_ALERT_WEBHOOK"},
    },
    "routes": {
        "P0": ["console", "webhook"],
        "P1": ["console", "webhook"],
        "P2": ["console"],
        "P3": ["console"],
    },
    "escalation": {
        "P0": {"after_minutes": 5, "repeat_minutes": 10},
        "P1": {"after_minutes": 15, "repeat_minutes": 30},
        "P2": {"after_minutes": 60, "repeat_minutes": 120},
        "P3": {"after_minutes": 0, "repeat_minutes": 0},
    },
    "dedupe_minutes": 5,
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _load_config() -> dict[str, Any]:
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    for key in ("channels", "routes", "escalation"):
        if isinstance(data.get(key), dict):
            merged[key].update(data[key])
    merged["dedupe_minutes"] = data.get("dedupe_minutes", merged["dedupe_minutes"])
    return merged


class AlertDispatcher:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or _load_config()

    @property
    def routes(self) -> dict[str, list[str]]:
        return {
            str(key): [str(item) for item in value] for key, value in self.config["routes"].items()
        }

    @property
    def escalation(self) -> dict[str, dict[str, Any]]:
        return {str(key): dict(value) for key, value in self.config.get("escalation", {}).items()}

    def channel_status(self) -> dict[str, Any]:
        status: dict[str, Any] = {}
        for name, config in self.config.get("channels", {}).items():
            item = dict(config)
            if name == "webhook":
                env_name = str(config.get("url_env", "QT_ALERT_WEBHOOK"))
                item["configured"] = bool(os.environ.get(env_name))
                item["url_env"] = env_name
            else:
                item["configured"] = bool(config.get("enabled"))
            status[str(name)] = item
        return status

    def route_for(self, level: str) -> list[str]:
        return list(self.routes.get(level, self.routes.get("P3", ["console"])))

    def escalation_for(self, level: str) -> dict[str, Any]:
        return dict(self.escalation.get(level, {"after_minutes": 0, "repeat_minutes": 0}))

    def dispatch(self, alert: dict[str, Any], reason: str = "initial") -> list[dict[str, Any]]:
        deliveries: list[dict[str, Any]] = []
        for channel in self.route_for(str(alert.get("level", "P3"))):
            started = time.perf_counter()
            status, error = self._send(channel, alert, reason)
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            delivery = {
                "id": f"DLV-{uuid.uuid4().hex[:10].upper()}",
                "alert_id": alert.get("id"),
                "level": alert.get("level"),
                "title": alert.get("title"),
                "channel": channel,
                "reason": reason,
                "status": status,
                "error": error,
                "ts": _now(),
                "latency_ms": latency_ms,
            }
            deliveries.append(delivery)
            log_event(
                "info" if status == "delivered" else "warn",
                "alert_delivery",
                f"{alert.get('level')} {alert.get('title')} → {channel} {status}",
                alert_id=alert.get("id"),
                channel=channel,
                delivery_status=status,
                reason=reason,
            )
        return deliveries

    def _send(self, channel: str, alert: dict[str, Any], reason: str) -> tuple[str, str | None]:
        config = self.config.get("channels", {}).get(channel, {})
        if not config or not config.get("enabled", False):
            return "skipped", "通道未启用"
        if channel == "console":
            return "delivered", None
        if channel == "webhook":
            env_name = str(config.get("url_env", "QT_ALERT_WEBHOOK"))
            url = os.environ.get(env_name)
            if not url:
                return "skipped", f"未配置 {env_name}"
            payload = json.dumps(
                {
                    "id": alert.get("id"),
                    "level": alert.get("level"),
                    "title": alert.get("title"),
                    "detail": alert.get("detail"),
                    "ts": alert.get("ts"),
                    "source": alert.get("source", "system"),
                    "reason": reason,
                    "env": "SIM",
                },
                ensure_ascii=False,
            ).encode("utf-8")
            request = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            try:
                timeout = float(config.get("timeout_s", 3))
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    if 200 <= response.status < 300:
                        return "delivered", None
                    return "failed", f"HTTP {response.status}"
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return "failed", str(exc)
        return "skipped", "未实现的通道"

    def config_view(self) -> dict[str, Any]:
        return {
            "config_path": str(Path(CONFIG_PATH).relative_to(ROOT)).replace("\\", "/"),
            "channels": self.channel_status(),
            "routes": self.routes,
            "escalation": self.escalation,
            "dedupe_minutes": self.config.get("dedupe_minutes", 5),
        }


DISPATCHER = AlertDispatcher()
