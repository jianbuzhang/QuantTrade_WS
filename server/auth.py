"""Demo authentication and trading unlock.

This is intentionally a **demo** implementation:
- plaintext credentials in configs/auth.yaml
- fixed 6-digit unlock code
- in-memory sessions

Production must replace this with password hashing, TOTP/WebAuthn, expiry,
rate limiting, and server-side audit.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .config import AUTH


@dataclass
class Session:
    token: str
    username: str
    role: str
    name: str
    trading_unlocked: bool = False
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)

    def public(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "name": self.name,
            "role": self.role,
            "trading_unlocked": self.trading_unlocked,
            "created_at": self.created_at,
            "last_seen": self.last_seen,
        }


class AuthService:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self.lock = threading.RLock()
        self.ttl_seconds = 8 * 3600

    def login(self, username: str, password: str) -> Session:
        user = (AUTH.get("users") or {}).get(username)
        if not user or not secrets.compare_digest(str(user["password"]), str(password)):
            raise ValueError("用户名或密码错误")
        token = secrets.token_urlsafe(24)
        session = Session(
            token=token,
            username=username,
            role=str(user["role"]),
            name=str(user["name"]),
        )
        with self.lock:
            self.sessions[token] = session
        return session

    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        with self.lock:
            session = self.sessions.get(token)
            if not session:
                return None
            if time.time() - session.created_at > self.ttl_seconds:
                self.sessions.pop(token, None)
                return None
            session.last_seen = time.time()
            return session

    def unlock(self, token: str | None, code: str) -> Session:
        session = self.get(token)
        if not session:
            raise ValueError("会话已失效，请重新登录")
        if session.role == "viewer":
            raise ValueError("viewer 为只读角色，不能解锁交易")
        expected = str(AUTH.get("unlock_code", ""))
        if not secrets.compare_digest(expected, str(code)):
            raise ValueError("动态码错误（演示码见软件说明书）")
        session.trading_unlocked = True
        return session

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self.lock:
            self.sessions.pop(token, None)


AUTH_SERVICE = AuthService()
