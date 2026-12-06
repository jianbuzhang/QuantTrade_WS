"""Daily audit archive: JSONL + SHA-256 + HMAC manifest.

Archives are written under ``data/archives`` (override with ``QT_ARCHIVE_DIR``).
The manifest binds the date, row count, sequence range, file hash and signature;
``verify_archive`` can detect both file tampering and manifest tampering.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from datetime import date as date_cls
from pathlib import Path
from typing import Any

from .config import ROOT
from .store import StateStore


def archive_dir() -> Path:
    configured = os.environ.get("QT_ARCHIVE_DIR")
    path = Path(configured) if configured else ROOT / "data" / "archives"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _manifest_text(manifest: dict[str, Any]) -> str:
    fields = ("date", "count", "first_seq", "last_seq", "sha256")
    return "|".join(str(manifest[f]) for f in fields)


def _event_line(event: dict[str, Any]) -> str:
    return json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def archive_day(store: StateStore, day: str, actor: str = "risk") -> dict[str, Any]:
    try:
        date_cls.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("日期格式必须为 YYYY-MM-DD") from exc
    start = f"{day}T00:00:00"
    end = f"{day}T23:59:59.999999"
    events = store.audit_between(start, end)
    if not events:
        raise ValueError(f"{day} 没有可归档的审计事件")

    content = "\n".join(_event_line(event) for event in events) + "\n"
    payload = content.encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        "schema": 1,
        "date": day,
        "count": len(events),
        "first_seq": events[0].get("seq"),
        "last_seq": events[-1].get("seq"),
        "first_prev_hash": events[0].get("prev_hash"),
        "head_hash": events[-1].get("hash"),
        "sha256": digest,
        "generated_at": _now(),
        "generated_by": actor,
        "key_source": store.audit_key_source(),
    }
    manifest["signature"] = store.sign_text(_manifest_text(manifest))

    directory = archive_dir()
    data_path = directory / f"audit-{day}.jsonl"
    manifest_path = directory / f"audit-{day}.json"
    data_path.write_bytes(payload)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return manifest


def list_archives() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in sorted(archive_dir().glob("audit-*.json"), reverse=True):
        try:
            items.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return items


def get_archive(day: str) -> dict[str, Any] | None:
    path = archive_dir() / f"audit-{day}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def archive_file(day: str) -> Path | None:
    path = archive_dir() / f"audit-{day}.jsonl"
    return path if path.exists() else None


def verify_archive(store: StateStore, day: str) -> dict[str, Any]:
    manifest = get_archive(day)
    path = archive_file(day)
    if not manifest or not path:
        return {"ok": False, "date": day, "reason": "archive not found"}
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    result: dict[str, Any] = {
        "ok": True,
        "date": day,
        "count": manifest.get("count"),
        "sha256": digest,
        "reason": None,
    }
    if digest != manifest.get("sha256"):
        return {**result, "ok": False, "reason": "file hash mismatch"}
    if not store.verify_text(_manifest_text(manifest), str(manifest.get("signature", ""))):
        return {**result, "ok": False, "reason": "manifest signature mismatch"}

    try:
        events = [json.loads(line) for line in payload.decode("utf-8").splitlines() if line]
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {**result, "ok": False, "reason": "invalid JSONL"}
    if len(events) != manifest.get("count"):
        return {**result, "ok": False, "reason": "event count mismatch"}

    prev_hash = str(manifest.get("first_prev_hash") or "")
    for event in events:
        if str(event.get("prev_hash") or "") != prev_hash:
            return {**result, "ok": False, "reason": f"chain break at {event.get('id')}"}
        prev_hash = str(event.get("hash") or "")
    if prev_hash != str(manifest.get("head_hash") or ""):
        return {**result, "ok": False, "reason": "head hash mismatch"}
    return result
