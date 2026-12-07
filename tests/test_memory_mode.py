from __future__ import annotations

from server.state import TradingState


def test_memory_mode_audit_replay_and_export() -> None:
    st = TradingState(persist=False)
    st.audit_external("TEST_EVENT", "tester", "memory replay")
    replay = st.audit_replay(entity="system")
    assert replay["total"] >= 1
    assert replay["items"]

    filtered = st.audit_replay(action="TEST")
    assert filtered["total"] >= 1
    csv_text = st.audit_export(action="TEST")
    assert "TEST_EVENT" in csv_text
    assert st.audit_query(limit=10, action="TEST")["total"] >= 1
    assert st.audit_verify()["ok"] is True
    assert st.audit_detail(st.audit[0]["id"]) is not None


def test_memory_mode_risk_and_ledger_fallbacks() -> None:
    st = TradingState(persist=False)
    assert st.ledger_schema()["mode"] == "memory"
    assert st.idempotency_summary()["total"] >= 0
    assert st.risk_decisions()["total"] == 0
    assert st.risk_decision_detail("none") is None
    assert st.risk_decision_summary()["total"] == 0
    assert st.runbook_coverage()["ok"] is True
    assert st.recovery_check("manual")["ok"] is True
    assert st.risk_breaker_view()["active"] is False
    assert st.disaster_overview()["items"]
    assert st.risk_drill_overview()["items"]
