"""Configuration loading for the simulation BFF."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .config_validation import validate_configs

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "configs"
CONSOLE_DIR = ROOT / "console"
DOCS_DIR = ROOT / "docs"


def _load(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


_instruments_doc = _load("instruments.yaml")
_risk_doc = _load("risk.yaml")
_costs_doc = _load("costs.yaml")
_orders_doc = _load("orders.yaml")
AUTH: dict[str, Any] = _load("auth.yaml")

INSTRUMENTS: dict[str, dict[str, Any]] = _instruments_doc["instruments"]
ACCOUNT: dict[str, Any] = _risk_doc["account"]
LIMITS: dict[str, Any] = _risk_doc["limits"]
RISK_BUCKETS: list[dict[str, Any]] = _risk_doc.get("risk_buckets", [])
NEWS: dict[str, Any] = _risk_doc.get("news", {})
COSTS: dict[str, Any] = _costs_doc["costs"]
ORDER_ROUTING: dict[str, Any] = _orders_doc

CONFIG_STATUS: dict[str, Any] = validate_configs(_instruments_doc, _risk_doc, _costs_doc, AUTH)

APP_VERSION = "0.40.0"
APP_NAME = "QT Console BFF"
