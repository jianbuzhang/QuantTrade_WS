"""Authentication service: password hash + JWT + TOTP + rate limit.

Production-shaped but demo-configurable:
- passwords are PBKDF2 hashes in configs/auth.yaml
- access tokens are HS256 JWTs, server-side sessions support revocation
- login is two-step: password -> short-lived pre-auth token -> TOTP -> access token
- trading unlock requires a fresh TOTP and is role-gated
- demo-only TOTP preview can be disabled with demo_mode/allow_totp_preview
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .config import AUTH
from .security import (
    SecurityError,
    create_jwt,
    totp_code,
    totp_uri,
    verify_jwt,
    verify_password,
    verify_totp,
)


class AuthError(Exception):
    pass


class RateLimited(Exception):
    def __init__(self, retry_after: int = 60):
        super().__init__("尝试过于频繁，请稍后再试")
        self.retry_after = max(1, int(retry_after))


@dataclass
class Session:
    sid: str
    username: str
    role: str
    name: str
    trading_unlocked: bool = False
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    expires_at: float = 0.0

    def public(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "name": self.name,
            "role": self.role,
            "trading_unlocked": self.trading_unlocked,
            "created_at": self.created_at,
            "last_seen": self.last_seen,
            "expires_at": self.expires_at,
        }


class AuthService:
    def __init__(self, secret: str | None = None) -> None:
        self.secret = secret or os.environ.get("QT_JWT_SECRET") or secrets.token_urlsafe(48)
        self.sessions: dict[str, Session] = {}
        self.failures: dict[str, list[float]] = {}
        self.lock = threading.RLock()
        self.ttl = int(AUTH.get("jwt_ttl_seconds", 8 * 3600))
        self.preauth_ttl = int(AUTH.get("preauth_ttl_seconds", 300))
        self.max_attempts = int(AUTH.get("max_login_attempts", 5))
        self.lockout = int(AUTH.get("lockout_seconds", 300))

    # ------------------------------------------------------------------ helpers
    def _user(self, username: str) -> dict[str, Any] | None:
        users = AUTH.get("users") or {}
        return users.get(username)

    def _keys(self, username: str, ip: str, scope: str = "pwd") -> list[str]:
        suffix = "" if scope == "pwd" else ":" + scope
        return [f"u:{username}{suffix}", f"ip:{ip}{suffix}"]

    def _check_rate(self, username: str, ip: str, scope: str = "pwd") -> None:
        now = time.time()
        with self.lock:
            for key in self._keys(username, ip, scope):
                attempts = [t for t in self.failures.get(key, []) if now - t < self.lockout]
                self.failures[key] = attempts
                if len(attempts) >= self.max_attempts:
                    raise RateLimited(self.lockout)

    def _record_failure(self, username: str, ip: str, scope: str = "pwd") -> None:
        now = time.time()
        with self.lock:
            for key in self._keys(username, ip, scope):
                attempts = [t for t in self.failures.get(key, []) if now - t < self.lockout]
                attempts.append(now)
                self.failures[key] = attempts

    def _clear_failures(self, username: str, ip: str, scope: str = "pwd") -> None:
        with self.lock:
            for key in self._keys(username, ip, scope):
                self.failures.pop(key, None)

    # ------------------------------------------------------------------ login
    def begin_login(self, username: str, password: str, ip: str = "") -> dict[str, Any]:
        """Step 1: verify password and return a short-lived TOTP challenge."""
        self._check_rate(username, ip)
        user = self._user(username)
        if not user or not verify_password(password, str(user.get("password_hash", ""))):
            self._record_failure(username, ip)
            raise AuthError("用户名或密码错误")
        self._clear_failures(username, ip)
        pre_token = create_jwt(
            {"sub": username, "role": user["role"], "typ": "preauth"},
            self.secret,
            self.preauth_ttl,
        )
        return {
            "stage": "totp",
            "pre_token": pre_token,
            "expires_in": self.preauth_ttl,
            "username": username,
            "name": user["name"],
        }

    def complete_totp(self, pre_token: str, code: str, ip: str = "") -> dict[str, Any]:
        """Step 2: verify TOTP and issue an access token."""
        try:
            payload = verify_jwt(pre_token, self.secret, expected_type="preauth")
        except SecurityError as exc:
            raise AuthError("登录挑战已失效，请重新输入密码") from exc
        username = str(payload.get("sub", ""))
        user = self._user(username)
        if not user:
            raise AuthError("用户不存在")
        self._check_rate(username, ip, "totp")
        if not verify_totp(str(user.get("totp_secret", "")), code):
            self._record_failure(username, ip, "totp")
            raise AuthError("动态码错误或已过期")
        self._clear_failures(username, ip, "totp")
        now = time.time()
        sid = secrets.token_urlsafe(16)
        session = Session(
            sid=sid,
            username=username,
            role=str(user["role"]),
            name=str(user["name"]),
            created_at=now,
            last_seen=now,
            expires_at=now + self.ttl,
        )
        with self.lock:
            self.sessions[sid] = session
        token = create_jwt(
            {"sub": username, "role": session.role, "sid": sid, "typ": "access"},
            self.secret,
            self.ttl,
        )
        return {"token": token, **session.public(), "expires_in": self.ttl}

    # ------------------------------------------------------------------ session
    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        try:
            payload = verify_jwt(token, self.secret, expected_type="access")
        except SecurityError:
            return None
        sid = str(payload.get("sid", ""))
        with self.lock:
            session = self.sessions.get(sid)
            if not session:
                return None
            if time.time() >= session.expires_at:
                self.sessions.pop(sid, None)
                return None
            session.last_seen = time.time()
            return session

    def verify_step_up(self, session: Session, code: str, ip: str = "") -> None:
        """Verify a fresh TOTP for a high-risk action without changing trade unlock."""
        user = self._user(session.username)
        if not user:
            raise AuthError("用户不存在")
        self._check_rate(session.username, ip, "totp")
        if not verify_totp(str(user.get("totp_secret", "")), code):
            self._record_failure(session.username, ip, "totp")
            raise AuthError("动态码错误或已过期")
        self._clear_failures(session.username, ip, "totp")

    def unlock(self, session: Session, code: str, ip: str = "") -> Session:
        if session.role not in ("trader", "risk"):
            raise AuthError("仅交易员/风控角色可解锁交易")
        user = self._user(session.username)
        if not user:
            raise AuthError("用户不存在")
        self._check_rate(session.username, ip, "totp")
        if not verify_totp(str(user.get("totp_secret", "")), code):
            self._record_failure(session.username, ip, "totp")
            raise AuthError("动态码错误或已过期")
        self._clear_failures(session.username, ip, "totp")
        session.trading_unlocked = True
        session.last_seen = time.time()
        return session

    def logout(self, session: Session | None) -> None:
        if not session:
            return
        with self.lock:
            self.sessions.pop(session.sid, None)

    # ------------------------------------------------------------------ demo
    def preview_totp(self, username: str) -> dict[str, Any]:
        if not (AUTH.get("demo_mode") and AUTH.get("allow_totp_preview")):
            raise AuthError("演示动态码未启用")
        user = self._user(username)
        if not user:
            raise AuthError("用户不存在")
        secret = str(user.get("totp_secret", ""))
        now = time.time()
        return {
            "demo_mode": True,
            "username": username,
            "code": totp_code(secret, at=now),
            "expires_in": 30 - int(now % 30),
            "secret": secret,
            "otpauth_uri": totp_uri(secret, username),
        }


AUTH_SERVICE = AuthService()
