from __future__ import annotations

from pathlib import Path

from server.state import TradingState


def order(st: TradingState) -> dict:
    quote = st.quotes["XAUUSD"]
    return {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
    }


def test_kill_switch_file_flag_blocks_orders(tmp_path, monkeypatch) -> None:
    flag = tmp_path / "KILL_SWITCH"
    monkeypatch.setenv("QT_KILL_SWITCH_FILE", str(flag))
    st = TradingState(db_path=str(tmp_path / "kill_file.sqlite3"))
    flag.write_text("stop", encoding="utf-8")

    preview = st.preview(order(st))
    assert preview["ok"] is False
    assert any(check["rule"] == "kill_switch" and not check["ok"] for check in preview["checks"])
    assert st.kill_active is True
    assert all(strategy["status"] == "stopped" for strategy in st.strategies)
    assert st.audit_query(limit=10, action="KILL_SWITCH_FILE")["total"] >= 1
    assert any(alert["title"] == "Kill Switch 文件标志" for alert in st.alerts)

    Path(flag).unlink()
    assert st.sync_kill_switch_file()["present"] is False
