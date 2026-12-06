from __future__ import annotations

import pytest

from server.auth import AuthError, AuthService, RateLimited
from server.config import AUTH
from server.security import totp_code


def fresh() -> AuthService:
    return AuthService(secret="test-secret")


def code_for(username: str) -> str:
    return totp_code(AUTH["users"][username]["totp_secret"])


def login(auth: AuthService, username: str = "trader", ip: str = "10.0.0.1"):
    challenge = auth.begin_login(username, "demo1234", ip)
    result = auth.complete_totp(challenge["pre_token"], code_for(username), ip)
    session = auth.get(result["token"])
    assert session is not None
    return result["token"], session


def test_two_step_login_issues_access_token() -> None:
    auth = fresh()
    challenge = auth.begin_login("trader", "demo1234", "10.0.0.1")
    assert challenge["stage"] == "totp"
    assert challenge["pre_token"]

    result = auth.complete_totp(challenge["pre_token"], code_for("trader"), "10.0.0.1")
    assert result["token"]
    assert result["role"] == "trader"
    assert result["trading_unlocked"] is False
    assert result["expires_at"] > 0
    assert auth.get(result["token"]) is not None


def test_wrong_password_rejected() -> None:
    auth = fresh()
    with pytest.raises(AuthError):
        auth.begin_login("trader", "wrong", "10.0.0.1")


def test_wrong_totp_rejected() -> None:
    auth = fresh()
    challenge = auth.begin_login("trader", "demo1234", "10.0.0.1")
    wrong = code_for("risk")
    with pytest.raises(AuthError):
        auth.complete_totp(challenge["pre_token"], wrong, "10.0.0.1")


def test_login_rate_limit() -> None:
    auth = fresh()
    for _ in range(auth.max_attempts):
        with pytest.raises(AuthError):
            auth.begin_login("trader", "wrong", "10.0.0.2")
    with pytest.raises(RateLimited):
        auth.begin_login("trader", "wrong", "10.0.0.2")


def test_unlock_trader_with_totp() -> None:
    auth = fresh()
    token, session = login(auth)
    unlocked = auth.unlock(session, code_for("trader"), "10.0.0.1")
    assert unlocked.trading_unlocked is True
    assert auth.get(token).trading_unlocked is True


def test_viewer_cannot_unlock() -> None:
    auth = fresh()
    _, session = login(auth, "viewer")
    with pytest.raises(AuthError):
        auth.unlock(session, code_for("viewer"), "10.0.0.1")


def test_logout_revokes_session() -> None:
    auth = fresh()
    token, session = login(auth)
    auth.logout(session)
    assert auth.get(token) is None


def test_expired_session_is_rejected() -> None:
    auth = fresh()
    auth.ttl = -1
    challenge = auth.begin_login("trader", "demo1234", "10.0.0.1")
    result = auth.complete_totp(challenge["pre_token"], code_for("trader"), "10.0.0.1")
    assert auth.get(result["token"]) is None


def test_tampered_preauth_rejected() -> None:
    auth = fresh()
    challenge = auth.begin_login("trader", "demo1234", "10.0.0.1")
    with pytest.raises(AuthError):
        auth.complete_totp(challenge["pre_token"] + "x", code_for("trader"), "10.0.0.1")
