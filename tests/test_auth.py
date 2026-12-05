from __future__ import annotations

import pytest

from server.auth import AuthService


def test_login_success_and_roles() -> None:
    auth = AuthService()
    trader = auth.login("trader", "demo1234")
    assert trader.role == "trader"
    assert trader.trading_unlocked is False
    risk = auth.login("risk", "demo1234")
    assert risk.role == "risk"
    viewer = auth.login("viewer", "demo1234")
    assert viewer.role == "viewer"


def test_login_failure() -> None:
    auth = AuthService()
    with pytest.raises(ValueError):
        auth.login("trader", "wrong")
    with pytest.raises(ValueError):
        auth.login("nobody", "demo1234")


def test_unlock_requires_correct_code() -> None:
    auth = AuthService()
    session = auth.login("trader", "demo1234")
    with pytest.raises(ValueError):
        auth.unlock(session.token, "000000")
    assert session.trading_unlocked is False
    unlocked = auth.unlock(session.token, "123456")
    assert unlocked.trading_unlocked is True


def test_session_lookup_and_logout() -> None:
    auth = AuthService()
    session = auth.login("trader", "demo1234")
    assert auth.get(session.token) is session
    auth.logout(session.token)
    assert auth.get(session.token) is None
    assert auth.get(None) is None
    assert auth.get("bogus") is None


def test_viewer_cannot_unlock_trading() -> None:
    auth = AuthService()
    viewer = auth.login("viewer", "demo1234")
    with pytest.raises(ValueError):
        auth.unlock(viewer.token, "123456")
    assert viewer.trading_unlocked is False
