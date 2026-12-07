"""Structured application logs (JSONL) with redaction and a small query API.

This is deliberately separate from the append-only audit chain:

- audit: business decisions, hash-chained, tamper-evident;
- structured logs: request/telemetry/diagnostic events for operations, query
  and Loki/Promtail collection.

Every record carries stable labels (``service`` / ``env`` / ``level`` /
``event``) so it can be indexed without parsing the message. Sensitive values
are redacted before they reach memory or disk.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .auditctx import ACTOR, CLIENT_IP, REQUEST_ID, REQUEST_PATH
from .config import APP_NAME, APP_VERSION, ROOT

LOG_DIR = ROOT / "data" / "logs"
SERVICE = "qt-bff"
ENV = "SIM"
MAX_BYTES = 10 * 1024 * 1024
RING_SIZE = 1000

SENSITIVE_KEYS = {
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "totp",
    "pre_token",
}
TOKEN_PATTERN = re.compile(r"(?i)(bearer\s+)[a-z0-9._\-]+")

FIELD_DICTIONARY: dict[str, str] = {
    "id": "日志唯一 ID（LOG-xxxxxxxx）",
    "ts": "UTC ISO 8601 时间戳",
    "level": "debug / info / warn / error",
    "event": "稳定事件名，如 http_request / audit / account_sync",
    "message": "可读消息（已脱敏）",
    "service": "服务标签，固定 qt-bff",
    "env": "环境标签，SIM / LIVE",
    "app": "应用名",
    "version": "应用版本",
    "request_id": "请求 ID，与响应头 X-Request-ID 一致",
    "actor": "操作者用户名或 anonymous",
    "ip": "客户端 IP",
    "path": "路由模板或请求路径",
    "method": "HTTP 方法",
    "status": "HTTP 状态码",
    "latency_ms": "请求耗时（毫秒）",
    "action": "审计动作，如 ORDER_FILLED",
    "entity": "审计实体，如订单/持仓 ID",
    "audit_id": "关联的审计事件 ID",
    "order_id": "关联订单 ID",
    "symbol": "交易品种",
    "detail": "结构化补充字段",
}

_LOCK = threading.Lock()
_RING: deque[dict[str, Any]] = deque(maxlen=RING_SIZE)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _day() -> str:
    return datetime.now(UTC).date().isoformat()


def _file_for(day: str) -> Path:
    return LOG_DIR / f"app-{day}.jsonl"


def _redact_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in SENSITIVE_KEYS)


def redact(value: Any) -> Any:
    """Recursively mask credentials and bearer tokens."""
    if isinstance(value, dict):
        return {
            str(k): ("***redacted***" if _redact_key(str(k)) else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return TOKEN_PATTERN.sub(r"\1***redacted***", value)
    return value


def log_event(level: str, event: str, message: str, **fields: Any) -> dict[str, Any]:
    """Append one JSONL record and keep it in the in-memory ring."""
    record: dict[str, Any] = {
        "id": f"LOG-{uuid.uuid4().hex[:10].upper()}",
        "ts": _now(),
        "level": level,
        "event": event,
        "message": redact(message),
        "service": SERVICE,
        "env": ENV,
        "app": APP_NAME,
        "version": APP_VERSION,
        "request_id": fields.pop("request_id", None) or REQUEST_ID.get(),
        "actor": fields.pop("actor", None) or ACTOR.get() or "anonymous",
        "ip": fields.pop("ip", None) or CLIENT_IP.get(),
        "path": fields.pop("path", None) or REQUEST_PATH.get(),
    }
    record.update({key: redact(value) for key, value in fields.items()})
    record = redact(record)
    with _LOCK:
        _RING.append(record)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            path = _file_for(str(record["ts"])[:10])
            if path.exists() and path.stat().st_size > MAX_BYTES:
                rotated = path.with_suffix(".1.jsonl")
                if rotated.exists():
                    rotated.unlink()
                path.replace(rotated)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass
    return record


def _read_day(day: str) -> list[dict[str, Any]]:
    path = _file_for(day)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows


def query_logs(
    limit: int = 50,
    offset: int = 0,
    level: str | None = None,
    event: str | None = None,
    q: str | None = None,
    day: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    rows = _read_day(day or _day())
    if not rows:
        rows = list(_RING)
    if level and level != "all":
        rows = [item for item in rows if item.get("level") == level]
    if event and event != "all":
        rows = [item for item in rows if str(item.get("event", "")).startswith(event)]
    if q:
        needle = q.lower()
        rows = [item for item in rows if needle in json.dumps(item, ensure_ascii=False).lower()]
    rows.sort(key=lambda item: str(item.get("ts", "")), reverse=True)
    return {
        "items": rows[offset : offset + limit],
        "total": len(rows),
        "limit": limit,
        "offset": offset,
        "filters": {"level": level or "all", "event": event or "all", "q": q or ""},
    }


def logs_schema() -> dict[str, Any]:
    return {
        "format": "jsonl",
        "service": SERVICE,
        "env": ENV,
        "version": APP_VERSION,
        "path": str(LOG_DIR),
        "fields": FIELD_DICTIONARY,
        "levels": ["debug", "info", "warn", "error"],
        "redacted_keys": sorted(SENSITIVE_KEYS),
        "retention_days": 7,
        "rotation": "daily + 10 MB size rotation",
        "loki": {
            "labels": ["service", "env", "level", "event"],
            "config": "deploy/promtail/promtail.yml",
        },
    }


def log_file(day: str) -> Path | None:
    path = _file_for(day)
    return path if path.exists() else None
