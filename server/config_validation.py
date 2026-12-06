"""Configuration validation and secret-material checks.

The BFF refuses to start on invalid configuration. In ``QT_ENV=production``
the process additionally requires externally provided JWT/audit keys and
rejects demo authentication switches.
"""

from __future__ import annotations

import base64
import os
from typing import Any

MIN_SECRET_LEN = 32
ROLES = {"trader", "risk", "approver", "viewer"}
REQUIRED_LIMITS = (
    "per_trade_risk_pct",
    "hard_trade_risk_pct",
    "max_daily_loss_pct",
    "max_weekly_loss_pct",
    "max_monthly_loss_pct",
    "max_drawdown_pct",
    "max_open_positions",
    "max_leverage",
    "correlation_bucket_pct",
    "news_window_minutes",
    "stale_tick_seconds",
)
FORBIDDEN_KEYS = {"api_key", "apikey", "secret_key", "private_key", "access_token"}


class ConfigError(RuntimeError):
    """Raised when configuration cannot be trusted for startup."""


def _require(mapping: dict[str, Any], key: str, context: str) -> Any:
    if key not in mapping or mapping[key] in (None, ""):
        raise ConfigError(f"{context} 缺少必填项：{key}")
    return mapping[key]


def _positive(value: Any, context: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{context} 必须为数字") from exc
    if number <= 0:
        raise ConfigError(f"{context} 必须大于 0")
    return number


def _base32_ok(secret: str) -> bool:
    if not secret:
        return False
    padded = secret.upper() + "=" * ((8 - len(secret) % 8) % 8)
    try:
        return len(base64.b32decode(padded)) >= 10
    except Exception:
        return False


def _scan_forbidden_keys(value: Any, path: str = "") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key).lower()
            if key_text in FORBIDDEN_KEYS:
                raise ConfigError(f"配置包含不允许的明文字段：{path}{key}")
            _scan_forbidden_keys(item, f"{path}{key}.")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _scan_forbidden_keys(item, f"{path}[{index}].")


def validate_configs(
    instruments_doc: dict[str, Any],
    risk_doc: dict[str, Any],
    costs_doc: dict[str, Any],
    auth_doc: dict[str, Any],
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    env = dict(os.environ if environ is None else environ)
    environment = env.get("QT_ENV", "development").lower()

    instruments = _require(instruments_doc, "instruments", "instruments.yaml")
    if not isinstance(instruments, dict) or not instruments:
        raise ConfigError("instruments.yaml instruments 必须为非空映射")
    for symbol, inst in instruments.items():
        if not isinstance(inst, dict):
            raise ConfigError(f"合约 {symbol} 配置必须为映射")
        for key in (
            "name",
            "digits",
            "contract_size",
            "pip_size",
            "base_price",
            "spread",
            "volatility",
            "max_lot",
            "session",
        ):
            _require(inst, key, f"合约 {symbol}")
        if int(inst["digits"]) < 0 or int(inst["digits"]) > 8:
            raise ConfigError(f"合约 {symbol} digits 超出范围")
        for key in ("contract_size", "pip_size", "base_price"):
            _positive(inst[key], f"合约 {symbol}.{key}")
        if float(inst["spread"]) < 0:
            raise ConfigError(f"合约 {symbol}.spread 不能为负")

    account = _require(risk_doc, "account", "risk.yaml")
    for key in ("account_id", "broker", "currency", "mode", "initial_balance", "leverage"):
        _require(account, key, "risk.yaml account")
    if str(account["mode"]) != "SIM":
        raise ConfigError("当前版本只允许 SIM 模式；实盘接入需完成 G4/G5 关卡")
    _positive(account["initial_balance"], "account.initial_balance")
    _positive(account["leverage"], "account.leverage")

    limits = _require(risk_doc, "limits", "risk.yaml")
    for key in REQUIRED_LIMITS:
        _positive(limits.get(key), f"limits.{key}")
    if float(limits["per_trade_risk_pct"]) > float(limits["hard_trade_risk_pct"]):
        raise ConfigError("limits.per_trade_risk_pct 不能大于 hard_trade_risk_pct")
    if float(limits["max_leverage"]) < 1:
        raise ConfigError("limits.max_leverage 不能小于 1")
    if int(limits["max_open_positions"]) < 1:
        raise ConfigError("limits.max_open_positions 必须大于 0")

    buckets = risk_doc.get("risk_buckets", [])
    if not isinstance(buckets, list) or not buckets:
        raise ConfigError("risk.yaml 至少需要一个风险桶")
    for bucket in buckets:
        _require(bucket, "name", "risk_bucket")
        _positive(bucket.get("limit_pct"), f"risk_bucket {bucket.get('name')}.limit_pct")

    costs = _require(costs_doc, "costs", "costs.yaml")
    _positive(costs.get("commission_per_lot_round_trip"), "costs.commission_per_lot_round_trip")
    if float(costs.get("slippage_pips_default", 0)) < 0:
        raise ConfigError("costs.slippage_pips_default 不能为负")

    users = _require(auth_doc, "users", "auth.yaml")
    if not isinstance(users, dict) or not users:
        raise ConfigError("auth.yaml users 必须为非空映射")
    for username, user in users.items():
        _require(user, "role", f"auth 用户 {username}")
        if user["role"] not in ROLES:
            raise ConfigError(f"auth 用户 {username} 角色非法：{user['role']}")
        password_hash = str(_require(user, "password_hash", f"auth 用户 {username}"))
        if not password_hash.startswith("pbkdf2_sha256$") or len(password_hash.split("$")) != 4:
            raise ConfigError(f"auth 用户 {username} password_hash 不是 PBKDF2 哈希")
        if not _base32_ok(str(user.get("totp_secret", ""))):
            raise ConfigError(f"auth 用户 {username} totp_secret 非法")
    _scan_forbidden_keys(auth_doc, "auth.")

    production_checks: list[str] = []
    if environment == "production":
        jwt = env.get("QT_JWT_SECRET", "")
        audit = env.get("QT_AUDIT_KEY", "")
        if len(jwt) < MIN_SECRET_LEN:
            raise ConfigError(f"生产环境必须设置 QT_JWT_SECRET（至少 {MIN_SECRET_LEN} 字符）")
        if len(audit) < MIN_SECRET_LEN:
            raise ConfigError(f"生产环境必须设置 QT_AUDIT_KEY（至少 {MIN_SECRET_LEN} 字符）")
        if auth_doc.get("demo_mode") or auth_doc.get("allow_totp_preview"):
            raise ConfigError("生产环境必须关闭 demo_mode / allow_totp_preview")
        if auth_doc.get("demo_only"):
            raise ConfigError("生产环境必须关闭 auth.demo_only")
        production_checks.extend(["QT_JWT_SECRET", "QT_AUDIT_KEY", "demo_disabled"])

    return {
        "environment": environment,
        "instruments": len(instruments),
        "users": len(users),
        "production_checks": production_checks,
    }
