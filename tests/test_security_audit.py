from __future__ import annotations

from pathlib import Path

from scripts.security_audit import audit_repo, scan_text


def test_secret_scanner_detects_credentials() -> None:
    findings = scan_text(
        'QT_JWT_SECRET = "super-secret-value"\naws_key = "AKIAABCDEFGHIJKLMNOP"\n',
        "sample.py",
    )
    ids = {item["id"] for item in findings}
    assert "literal_jwt_secret" in ids
    assert "aws_access_key" in ids


def test_secret_scanner_ignores_placeholders() -> None:
    text = 'QT_JWT_SECRET = "${QT_JWT_SECRET}"\nheaders = {"Authorization": "Bearer <token>"}\n'
    assert scan_text(text, "sample.py") == []


def test_repository_security_audit_passes() -> None:
    result = audit_repo(Path(__file__).resolve().parent.parent)
    assert result["ok"] is True, result["checks"]
    assert result["findings"] == []
    assert result["tracked_secret_files"] == []
