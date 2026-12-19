import pytest
from ultimate_ai.paper_trading import PaperTradingEngine


def engine(tmp_path):
    return PaperTradingEngine(tmp_path / "paper.db")


def test_open_trade_uses_half_percent_risk_and_returns_id(tmp_path):
    e = engine(tmp_path)
    trade = e.open_trade("xauusd", "LONG", 2000, 1990)
    assert trade["trade_id"] > 0
    assert trade["planned_risk"] == pytest.approx(50)
    assert trade["risk_fraction"] == pytest.approx(.005)
    assert e.summary()["open_trades"] == 1


def test_mark_price_updates_unrealized_pnl_and_equity(tmp_path):
    e = engine(tmp_path)
    trade = e.open_trade("XAUUSD", "LONG", 2000, 1990)
    e.mark_price(trade["trade_id"], 2010)
    summary = e.summary()
    assert summary["unrealized_pnl"] == pytest.approx(trade["quantity"] * 10)
    assert summary["account_equity"] > summary["cash_equity"]


def test_short_mark_to_market(tmp_path):
    e = engine(tmp_path)
    trade = e.open_trade("EURUSD", "SHORT", 1.1, 1.11)
    e.mark_price(trade["trade_id"], 1.09)
    assert e.summary()["unrealized_pnl"] > 0


def test_gross_exposure_caps_multiple_open_positions(tmp_path):
    e = engine(tmp_path)
    first = e.open_trade("A", "LONG", 100, 99)
    # The first position is sized to $50 risk, notional $5,000.
    second = e.open_trade("B", "LONG", 100, 99)
    assert first["notional"] + second["notional"] <= 10000


def test_daily_loss_blocks_new_trades_including_open_loss(tmp_path):
    e = engine(tmp_path)
    trade = e.open_trade("XAUUSD", "LONG", 2000, 1990)
    # A sufficiently large adverse mark breaches 3% of account equity.
    e.mark_price(trade["trade_id"], 1300)
    with pytest.raises(PermissionError, match="Daily loss limit"):
        e.open_trade("EURUSD", "LONG", 1.1, 1.09)


def test_close_trade_realizes_pnl_and_removes_open_exposure(tmp_path):
    e = engine(tmp_path)
    trade = e.open_trade("XAUUSD", "LONG", 2000, 1990)
    result = e.close_trade(trade["trade_id"], 2020)
    assert result["pnl"] > 0
    summary = e.summary()
    assert summary["open_trades"] == 0
    assert summary["unrealized_pnl"] == 0
    assert summary["realized_pnl"] == pytest.approx(result["pnl"])


def test_legacy_database_gets_last_price_column(tmp_path):
    import sqlite3
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
            side TEXT NOT NULL, entry REAL NOT NULL, stop REAL NOT NULL,
            quantity REAL NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN',
            exit_price REAL, pnl REAL, opened_at TEXT NOT NULL, closed_at TEXT
        )""")
    e = PaperTradingEngine(path)
    assert "last_price" in {r["name"] for r in e._connect().execute("PRAGMA table_info(trades)")}
    assert e.summary()["account_equity"] == 10000


def test_invalid_exit_price_rejected(tmp_path):
    e = engine(tmp_path)
    trade = e.open_trade("XAUUSD", "LONG", 2000, 1990)
    with pytest.raises(ValueError):
        e.close_trade(trade["trade_id"], float("nan"))
