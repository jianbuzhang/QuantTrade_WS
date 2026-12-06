from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def fresh() -> TradingState:
    return TradingState(persist=False)


def test_request_and_second_person_approval_executes_kill_switch() -> None:
    st = fresh()
    approval = st.request_approval("KILL_SWITCH", "pytest review", "risk.one")
    assert approval["status"] == "PENDING"
    assert approval["requested_by"] == "risk.one"
    assert st.snapshot()["approvals"][0]["id"] == approval["id"]

    try:
        st.approve_approval(approval["id"], "risk.one")
        raise AssertionError("self approval should fail")
    except ValueError as exc:
        assert "不能复核自己" in str(exc)

    result = st.approve_approval(approval["id"], "approver.two", "second pair")
    assert result["status"] == "EXECUTED"
    assert result["decided_by"] == "approver.two"
    assert result["result"]["kill_switch"] is True
    assert result["result"]["closed"] >= 3
    assert st.kill_active is True
    assert st.snapshot()["approvals"][0]["status"] == "EXECUTED"

    try:
        st.approve_approval(approval["id"], "approver.three")
        raise AssertionError("double approval should fail")
    except ValueError as exc:
        assert "不能复核" in str(exc)


def test_pending_duplicate_and_reject() -> None:
    st = fresh()
    first = st.request_approval("KILL_SWITCH", "first", "risk.one")
    try:
        st.request_approval("KILL_SWITCH", "second", "risk.two")
        raise AssertionError("duplicate pending request should fail")
    except ValueError as exc:
        assert "已有待复核" in str(exc)

    rejected = st.reject_approval(first["id"], "approver.two", "not now")
    assert rejected["status"] == "REJECTED"
    assert rejected["decided_by"] == "approver.two"
    assert st.kill_active is False

    try:
        st.approve_approval(first["id"], "approver.two")
        raise AssertionError("rejected request cannot be approved")
    except ValueError as exc:
        assert "不能复核" in str(exc)


def test_flatten_all_requires_second_person() -> None:
    st = fresh()
    approval = st.request_approval("FLATTEN_ALL", "flatten review", "trader.one")
    assert approval["action"] == "FLATTEN_ALL"
    assert approval["status"] == "PENDING"
    try:
        st.approve_approval(approval["id"], "trader.one")
        raise AssertionError("self approval should fail")
    except ValueError as exc:
        assert "不能复核自己" in str(exc)
    result = st.approve_approval(approval["id"], "approver.two", "second pair")
    assert result["status"] == "EXECUTED"
    assert result["result"]["closed"] >= 3
    assert st.positions == []


def test_expired_request_cannot_be_approved() -> None:
    st = fresh()
    approval = st.request_approval("KILL_SWITCH", "expire", "risk.one")
    for item in st._approvals:  # noqa: SLF001 - memory-only test
        if item["id"] == approval["id"]:
            item["expires_at"] = "2000-01-01T00:00:00+00:00"
    try:
        st.approve_approval(approval["id"], "approver.two")
        raise AssertionError("expired request should fail")
    except ValueError as exc:
        assert "已过期" in str(exc)
    assert st._approvals[0]["status"] == "EXPIRED"  # noqa: SLF001


def test_approval_persists_in_sqlite(tmp_path) -> None:
    db = tmp_path / "approvals.sqlite3"
    st = TradingState(db_path=str(db))
    approval = st.request_approval("KILL_SWITCH", "persist", "risk.one")
    restarted = TradingState(db_path=str(db))
    pending = restarted.list_approvals("PENDING")
    assert any(item["id"] == approval["id"] for item in pending)
    result = restarted.approve_approval(approval["id"], "approver.two")
    assert result["status"] == "EXECUTED"
    assert restarted.kill_active is True


def api_login(client: TestClient, username: str) -> tuple[str, str]:
    challenge = client.post(
        "/api/v1/auth/login", json={"username": username, "password": "demo1234"}
    ).json()
    code = client.get(f"/api/v1/auth/totp-preview?username={username}").json()["code"]
    session = client.post(
        "/api/v1/auth/totp", json={"pre_token": challenge["pre_token"], "code": code}
    ).json()
    return session["token"], code


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_api_dual_approval_flow() -> None:
    with TestClient(app) as client:
        risk_token, risk_code = api_login(client, "risk")
        assert (
            client.post(
                "/api/v1/auth/unlock", json={"code": risk_code}, headers=auth(risk_token)
            ).status_code
            == 200
        )
        approver_token, approver_code = api_login(client, "approver")

        created = client.post(
            "/api/v1/approvals",
            json={"action": "KILL_SWITCH", "confirm": "KILL", "reason": "api test"},
            headers=auth(risk_token),
        )
        assert created.status_code == 202, created.text
        approval = created.json()["approval"]
        assert approval["status"] == "PENDING"

        self_review = client.post(
            f"/api/v1/approvals/{approval['id']}/approve",
            json={"confirm": "APPROVE", "code": risk_code},
            headers=auth(risk_token),
        )
        assert self_review.status_code == 409

        approved = client.post(
            f"/api/v1/approvals/{approval['id']}/approve",
            json={"confirm": "APPROVE", "code": approver_code},
            headers=auth(approver_token),
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approval"]["status"] == "EXECUTED"
        snapshot = client.get("/api/v1/snapshot").json()
        assert snapshot["risk"]["kill_switch"] is True
        assert snapshot["approvals"][0]["status"] == "EXECUTED"

        audit = client.get("/api/v1/audit?q=APPROVAL&limit=20").json()
        actions = {item["action"] for item in audit["items"]}
        assert {"APPROVAL_REQUESTED", "APPROVAL_APPROVED"} <= actions

        # Restore the demo state after the destructive test.
        reset = client.post("/api/v1/demo/reset", headers=auth(risk_token))
        assert reset.status_code == 200


def test_api_flatten_all_requires_second_approval() -> None:
    with TestClient(app) as client:
        risk_token, risk_code = api_login(client, "risk")
        client.post("/api/v1/auth/unlock", json={"code": risk_code}, headers=auth(risk_token))
        approver_token, approver_code = api_login(client, "approver")

        created = client.post(
            "/api/v1/positions/flatten-all",
            json={"confirm": "FLATTEN", "reason": "api flatten test"},
            headers=auth(risk_token),
        )
        assert created.status_code == 202, created.text
        approval = created.json()["approval"]
        assert approval["action"] == "FLATTEN_ALL"
        assert approval["status"] == "PENDING"

        missing_confirm = client.post(
            "/api/v1/positions/flatten-all",
            json={"reason": "no confirm"},
            headers=auth(risk_token),
        )
        assert missing_confirm.status_code in (400, 409, 422)

        approved = client.post(
            f"/api/v1/approvals/{approval['id']}/approve",
            json={"confirm": "APPROVE", "code": approver_code},
            headers=auth(approver_token),
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approval"]["status"] == "EXECUTED"
        assert client.get("/api/v1/snapshot").json()["positions"] == []

        client.post("/api/v1/demo/reset", headers=auth(risk_token))


def test_approver_cannot_unlock_trading() -> None:
    with TestClient(app) as client:
        token, code = api_login(client, "approver")
        response = client.post("/api/v1/auth/unlock", json={"code": code}, headers=auth(token))
        assert response.status_code == 400
