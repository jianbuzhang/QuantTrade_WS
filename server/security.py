"""Security primitives for authentication.

Demo-friendly but production-shaped:
- PBKDF2-HMAC-SHA256 password hashing (no external dependency)
- HS256 JWT access / pre-auth tokens
- RFC 6238 TOTP (HMAC-SHA1, 30s, 6 digits, +/-1 step)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from typing import Any

JWT_ISSUER = "qt-console"
JWT_ALG = "HS256"


class SecurityError(Exception):
    pass


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(value: str) -> bytes:
    pad = "=" * ((4 - len(value) % 4) % 4)
    return base64.urlsafe_b64decode(value + pad)


def hash_password(password: str, salt: str | None = None, iterations: int = 260_000) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations
    )
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def _sign(message: str, secret: str) -> str:
    return _b64e(hmac.new(secret.encode("utf-8"), message.encode("ascii"), hashlib.sha256).digest())


def create_jwt(payload: dict[str, Any], secret: str, ttl_seconds: int) -> str:
    now = int(time.time())
    body = dict(payload)
    body.setdefault("iat", now)
    body["exp"] = now + int(ttl_seconds)
    body.setdefault("iss", JWT_ISSUER)
    header = {"alg": JWT_ALG, "typ": "JWT"}
    h = _b64e(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64e(json.dumps(body, separators=(",", ":")).encode("utf-8"))
    message = f"{h}.{p}"
    return f"{message}.{_sign(message, secret)}"


def verify_jwt(token: str, secret: str, expected_type: str | None = None) -> dict[str, Any]:
    try:
        header_b64, payload_b64, signature = token.split(".")
        message = f"{header_b64}.{payload_b64}"
        if not hmac.compare_digest(_sign(message, secret), signature):
            raise SecurityError("invalid signature")
        header = json.loads(_b64d(header_b64))
        if header.get("alg") != JWT_ALG:
            raise SecurityError("unsupported algorithm")
        payload = json.loads(_b64d(payload_b64))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise SecurityError("token expired")
        if payload.get("iss") != JWT_ISSUER:
            raise SecurityError("invalid issuer")
        if expected_type and payload.get("typ") != expected_type:
            raise SecurityError("invalid token type")
        return payload
    except SecurityError:
        raise
    except Exception as exc:  # malformed token
        raise SecurityError("malformed token") from exc


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_key(secret: str) -> bytes:
    pad = "=" * ((8 - len(secret) % 8) % 8)
    return base64.b32decode((secret.upper() + pad).encode("ascii"))


def totp_code(secret: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    counter = max(0, int((time.time() if at is None else at) // step))
    digest = hmac.new(_totp_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10**digits)).zfill(digits)


def verify_totp(secret: str, code: str, at: float | None = None, window: int = 1) -> bool:
    if not code or not secret:
        return False
    now = time.time() if at is None else at
    expected = str(code).strip()
    for offset in range(-window, window + 1):
        if hmac.compare_digest(totp_code(secret, at=now + offset * 30), expected):
            return True
    return False


def totp_uri(secret: str, username: str, issuer: str = "QT Console") -> str:
    from urllib.parse import quote

    label = quote(f"{issuer}:{username}")
    return (
        f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
        "&algorithm=SHA1&digits=6&period=30"
    )
