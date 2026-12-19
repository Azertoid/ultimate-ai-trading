import sqlite3
import pytest
from ultimate_ai.paper_trading import PaperTradingEngine


def make_engine(tmp_path):
    return PaperTradingEngine(tmp_path / 'paper.db')


def test_open_mark_close_write_append_only_ledger_and_snapshots(tmp_path):
    e = make_engine(tmp_path)
    t = e.open_trade('XAUUSD', 'LONG', 2000, 1990)
    e.mark_price(t['trade_id'], 2005)
    e.close_trade(t['trade_id'], 2010)
    events = e.ledger_history()
    assert [x['event_type'] for x in reversed(events)] == [
        'TRADE_OPENED', 'POSITION_MARKED', 'TRADE_CLOSED']
    assert len(e.equity_snapshots()) == 3
    assert e.summary()['ledger_events'] == 3


def test_reconcile_after_restart(tmp_path):
    path = tmp_path / 'paper.db'
    e = PaperTradingEngine(path)
    t = e.open_trade('EURUSD', 'SHORT', 1.1, 1.11)
    e.mark_price(t['trade_id'], 1.09)
    restarted = PaperTradingEngine(path)
    report = restarted.reconcile()
    assert report['ok'] is True
    assert report['open_positions'] == 1
    assert report['unrealized_pnl'] > 0
    assert report['latest_snapshot_matches_current_equity'] is True


def test_legacy_database_is_migrated_without_losing_trades(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as db:
        db.execute('''CREATE TABLE trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
            side TEXT NOT NULL, entry REAL NOT NULL, stop REAL NOT NULL,
            quantity REAL NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN',
            exit_price REAL, pnl REAL, opened_at TEXT NOT NULL, closed_at TEXT)''')
        db.execute("INSERT INTO trades(symbol,side,entry,stop,quantity,status,opened_at) VALUES('ABC','LONG',100,99,1,'OPEN','2026-01-01T00:00:00+00:00')")
    e = PaperTradingEngine(path)
    assert len(e.history()) == 1
    assert 'last_price' in e.history()[0]
    assert e.reconcile()['open_positions'] == 1


def test_reconciliation_detects_inconsistent_closed_trade(tmp_path):
    e = make_engine(tmp_path)
    t = e.open_trade('ABC', 'LONG', 100, 99)
    with e._connect() as db:
        db.execute("UPDATE trades SET status='CLOSED' WHERE id=?", (t['trade_id'],))
    assert e.reconcile()['ok'] is False


def test_invalid_history_limit_rejected(tmp_path):
    e = make_engine(tmp_path)
    with pytest.raises(ValueError):
        e.ledger_history(0)
