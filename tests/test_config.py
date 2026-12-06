from __future__ import annotations

import copy
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from server.config_validation import ConfigError, validate_configs

ROOT = Path(__file__).resolve().parent.parent
CONFIGS = ROOT / "configs"


def load() -> tuple[dict, dict, dict, dict]:
    return tuple(
        yaml.safe_load((CONFIGS / name).read_text(encoding="utf-8"))
        for name in ("instruments.yaml", "risk.yaml", "costs.yaml", "auth.yaml")
    )


def test_current_configs_are_valid() -> None:
    instruments, risk, costs, auth = load()
    status = validate_configs(instruments, risk, costs, auth, {})
    assert status["environment"] == "development"
    assert status["instruments"] == 4
    assert status["users"] == 4
    assert status["production_checks"] == []


def test_production_requires_external_secrets() -> None:
    instruments, risk, costs, auth = load()
    with pytest.raises(ConfigError, match="QT_JWT_SECRET"):
        validate_configs(instruments, risk, costs, auth, {"QT_ENV": "production"})
    with pytest.raises(ConfigError, match="QT_AUDIT_KEY"):
        validate_configs(
            instruments,
            risk,
            costs,
            auth,
            {"QT_ENV": "production", "QT_JWT_SECRET": "x" * 32},
        )


def test_production_rejects_demo_switches() -> None:
    instruments, risk, costs, auth = load()
    with pytest.raises(ConfigError, match="demo_mode"):
        validate_configs(
            instruments,
            risk,
            costs,
            auth,
            {
                "QT_ENV": "production",
                "QT_JWT_SECRET": "x" * 32,
                "QT_AUDIT_KEY": "y" * 32,
            },
        )


def test_production_with_safe_auth_passes() -> None:
    instruments, risk, costs, auth = load()
    safe = copy.deepcopy(auth)
    safe["demo_only"] = False
    safe["demo_mode"] = False
    safe["allow_totp_preview"] = False
    status = validate_configs(
        instruments,
        risk,
        costs,
        safe,
        {
            "QT_ENV": "production",
            "QT_JWT_SECRET": "x" * 32,
            "QT_AUDIT_KEY": "y" * 32,
        },
    )
    assert status["production_checks"] == [
        "QT_JWT_SECRET",
        "QT_AUDIT_KEY",
        "demo_disabled",
    ]


def test_production_import_fails_before_serving() -> None:
    env = os.environ.copy()
    env["QT_ENV"] = "production"
    env.pop("QT_JWT_SECRET", None)
    env.pop("QT_AUDIT_KEY", None)
    result = subprocess.run(
        [sys.executable, "-c", "import server.config"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "QT_JWT_SECRET" in result.stderr


def test_invalid_risk_limits_fail_fast() -> None:
    instruments, risk, costs, auth = load()
    bad = copy.deepcopy(risk)
    bad["limits"]["per_trade_risk_pct"] = 2.0
    bad["limits"]["hard_trade_risk_pct"] = 1.0
    with pytest.raises(ConfigError, match="per_trade_risk_pct"):
        validate_configs(instruments, bad, costs, auth, {})

    bad = copy.deepcopy(risk)
    bad["limits"]["max_open_positions"] = 0
    with pytest.raises(ConfigError, match="max_open_positions"):
        validate_configs(instruments, bad, costs, auth, {})


def test_invalid_instrument_fails_fast() -> None:
    instruments, risk, costs, auth = load()
    bad = copy.deepcopy(instruments)
    del bad["instruments"]["XAUUSD"]["pip_size"]
    with pytest.raises(ConfigError, match="pip_size"):
        validate_configs(bad, risk, costs, auth, {})

    bad = copy.deepcopy(instruments)
    bad["instruments"]["XAUUSD"]["base_price"] = 0
    with pytest.raises(ConfigError, match="base_price"):
        validate_configs(bad, risk, costs, auth, {})


def test_live_mode_is_rejected() -> None:
    instruments, risk, costs, auth = load()
    bad = copy.deepcopy(risk)
    bad["account"]["mode"] = "LIVE"
    with pytest.raises(ConfigError, match="SIM"):
        validate_configs(instruments, bad, costs, auth, {})


def test_plaintext_or_invalid_credentials_rejected() -> None:
    instruments, risk, costs, auth = load()
    bad = copy.deepcopy(auth)
    bad["users"]["trader"]["password_hash"] = "demo1234"
    with pytest.raises(ConfigError, match="PBKDF2"):
        validate_configs(instruments, risk, costs, bad, {})

    bad = copy.deepcopy(auth)
    bad["users"]["trader"]["api_key"] = "plain"
    with pytest.raises(ConfigError, match="明文字段"):
        validate_configs(instruments, risk, costs, bad, {})

    bad = copy.deepcopy(auth)
    bad["users"]["trader"]["totp_secret"] = "not-base32!"
    with pytest.raises(ConfigError, match="totp_secret"):
        validate_configs(instruments, risk, costs, bad, {})
