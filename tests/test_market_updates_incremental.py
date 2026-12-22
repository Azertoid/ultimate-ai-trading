from datetime import datetime, timezone, timedelta
import json
import sqlite3
import pytest

from ultimate_ai.market_data import Candle
from ultimate_ai.market_updates import MarketDataUpdateManager, YahooChartProvider


class FakeStore:
    def __init__(self, path):
        self.path = str(path)
        with self._connect() as db:
            db.execute("""CREATE TABLE market_bars (
                symbol TEXT, interval TEXT, timestamp TEXT, source TEXT,
                open REAL, high REAL, low REAL, close REAL, volume REAL,
                currency TEXT, observation_status TEXT, retrieved_at TEXT,
                UNIQUE(symbol, interval, timestamp, source))""")

    def _connect(self):
        return sqlite3.connect(self.path)

    def ingest(self, candles):
        inserted = duplicate = 0
        with self._connect() as db:
            for c in candles:
                cur = db.execute("""INSERT OR IGNORE INTO market_bars
                    (symbol,interval,timestamp,source,open,high,low,close,volume,
                     currency,observation_status,retrieved_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    c.symbol, c.interval, c.timestamp.isoformat(), c.source,
                    c.open, c.high, c.low, c.close, c.volume, c.currency,
                    c.observation_status, c.retrieved_at.isoformat()))
                if cur.rowcount:
                    inserted += 1
                else:
                    duplicate += 1
        return {"status": "success", "inserted_rows": inserted,
                "duplicate_rows": duplicate, "rejected_rows": 0, "errors": []}


def candle(symbol, when, source="test_provider"):
    return Candle(symbol=symbol, interval="5m", timestamp=when,
                  open=100, high=101, low=99, close=100.5, volume=10,
                  source=source, observation_status="delayed",
                  retrieved_at=datetime.now(timezone.utc))


class RecordingProvider:
    name = "test_provider"

    def __init__(self):
        self.calls = []

    def fetch(self, symbol, interval, lookback="5d", *, start=None, end=None):
        self.calls.append({"symbol": symbol, "interval": interval,
                           "lookback": lookback, "start": start, "end": end})
        if len(self.calls) == 1:
            now = datetime.now(timezone.utc)
            return [candle(symbol, now - timedelta(minutes=15)),
                    candle(symbol, now - timedelta(minutes=10))]
        return []


def make_manager(tmp_path, provider):
    db_path = tmp_path / "market.db"
    store = FakeStore(db_path)
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "database": str(db_path), "interval": "5m", "lookback": "5d",
        "refresh_seconds": 300, "max_retries": 1,
        "retry_backoff_seconds": 0, "incremental_overlap_candles": 2,
        "symbols": [{"symbol": "TEST", "provider": "test_provider", "interval": "5m"}],
    }))
    return MarketDataUpdateManager(config_path, store=store,
                                   providers={"test_provider": provider}), store


def test_first_run_uses_lookback_and_second_run_uses_incremental_start(tmp_path):
    provider = RecordingProvider()
    manager, _ = make_manager(tmp_path, provider)

    first = manager.update_symbol(manager.config["symbols"][0])
    assert first["status"] == "SUCCESS"
    assert provider.calls[0]["start"] is None

    second = manager.update_symbol(manager.config["symbols"][0])
    assert second["status"] == "NO_NEW_DATA"
    assert provider.calls[1]["start"] is not None
    # Initial backfills intentionally use the provider's lookback argument and
    # do not send an explicit end timestamp. Verify overlap against the newest
    # candle actually persisted by the first run instead.
    with manager.store._connect() as db:
        latest_row = db.execute(
            "SELECT MAX(timestamp) FROM market_bars "
            "WHERE symbol=? AND interval=? AND source=?",
            ("TEST", "5m", "test_provider"),
        ).fetchone()
    latest = datetime.fromisoformat(latest_row[0])
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=timezone.utc)
    assert provider.calls[1]["start"] < latest


def test_incremental_no_data_is_not_reported_as_failure(tmp_path):
    provider = RecordingProvider()
    manager, _ = make_manager(tmp_path, provider)
    manager.update_symbol(manager.config["symbols"][0])
    result = manager.update_symbol(manager.config["symbols"][0])
    assert result["status"] == "NO_NEW_DATA"
    assert result["error"] == ""


def test_yahoo_incremental_request_uses_period_parameters(monkeypatch):
    captured = {}
    def fake_get_json(url):
        captured["url"] = url
        return {"chart": {"result": [{"timestamp": [],
                "indicators": {"quote": [{}]}}]}}
    monkeypatch.setattr("ultimate_ai.market_updates._get_json", fake_get_json)
    start = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
    end = start + timedelta(minutes=5)
    assert YahooChartProvider().fetch("BTC-USD", "5m", start=start, end=end) == []
    assert "period1=" in captured["url"]
    assert "period2=" in captured["url"]
    assert "range=" not in captured["url"]


def test_yahoo_initial_backfill_keeps_range_parameter(monkeypatch):
    captured = {}
    monkeypatch.setattr("ultimate_ai.market_updates._get_json", lambda url: (
        captured.setdefault("url", url) or {"chart": {"result": []}}))
    # Return a valid empty result and assert the initial request uses range.
    monkeypatch.setattr("ultimate_ai.market_updates._get_json", lambda url: (
        captured.update(url=url) or {"chart": {"result": [{"timestamp": [],
            "indicators": {"quote": [{}]}}]}}))
    with pytest.raises(RuntimeError, match="No usable OHLC candles"):
        YahooChartProvider().fetch("BTC-USD", "5m", "5d")
    assert "range=5d" in captured["url"]
