from __future__ import annotations

import pytest

from server.security import (
    SecurityError,
    create_jwt,
    hash_password,
    totp_code,
    verify_jwt,
    verify_password,
    verify_totp,
)


def test_password_hash_roundtrip() -> None:
    encoded = hash_password("demo1234", iterations=10_000)
    assert encoded.startswith("pbkdf2_sha256$")
    assert verify_password("demo1234", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("demo1234", "not-a-hash")


def test_jwt_roundtrip_and_validation() -> None:
    token = create_jwt({"sub": "trader", "typ": "access"}, "secret", 60)
    payload = verify_jwt(token, "secret", expected_type="access")
    assert payload["sub"] == "trader"
    assert payload["iss"] == "qt-console"

    with pytest.raises(SecurityError):
        verify_jwt(token + "x", "secret")
    with pytest.raises(SecurityError):
        verify_jwt(token, "other-secret")
    with pytest.raises(SecurityError):
        verify_jwt(token, "secret", expected_type="preauth")

    expired = create_jwt({"sub": "trader", "typ": "access"}, "secret", -10)
    with pytest.raises(SecurityError):
        verify_jwt(expired, "secret")


def test_totp_code_and_window() -> None:
    secret = "JBSWY3DPEHPK3PXP"
    code = totp_code(secret, at=0)
    assert len(code) == 6
    assert code.isdigit()
    assert verify_totp(secret, code, at=0)
    assert verify_totp(secret, code, at=30)  # +/-1 window
    assert not verify_totp(secret, "12345", at=0)
    assert not verify_totp(secret, code, at=120)
