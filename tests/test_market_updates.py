from datetime import datetime, timezone
import json

from ultimate_ai.market_data import Candle, MarketDataStore
from ultimate_ai.market_updates import MarketDataUpdateManager


class FakeProvider:
    def fetch(self, symbol, interval, lookback):
        return [Candle(symbol, interval, datetime(2026, 1, 1, tzinfo=timezone.utc),
                       100, 105, 95, 102, 10, source="fake",
                       observation_status="delayed")]


def test_manager_fetches_and_persists_market_data(tmp_path):
    cfg = {"database": str(tmp_path / "market.db"), "interval": "1h",
           "lookback": "5d", "refresh_seconds": 300, "max_retries": 1,
           "retry_backoff_seconds": 0,
           "symbols": [{"symbol": "XAUUSD=X", "provider": "fake", "interval": "1h"}]}
    path = tmp_path / "updates.json"
    path.write_text(json.dumps(cfg))
    store = MarketDataStore(tmp_path / "market.db")
    manager = MarketDataUpdateManager(path, store=store, providers={"fake": FakeProvider()})
    report = manager.run_once()
    assert report["successful"] == 1
    bars = store.get_bars("XAUUSD=X", "1h")
    assert len(bars) == 1
    assert bars[0]["source"] == "fake"
    with store._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM market_update_jobs").fetchone()[0] == 1


def test_manager_retries_then_reports_provider_failure(tmp_path):
    class Broken:
        def fetch(self, *args):
            raise RuntimeError("provider offline")
    cfg = {"database": str(tmp_path / "market.db"), "interval": "1h",
           "lookback": "5d", "refresh_seconds": 300, "max_retries": 2,
           "retry_backoff_seconds": 0,
           "symbols": [{"symbol": "XAUUSD=X", "provider": "broken", "interval": "1h"}]}
    path = tmp_path / "updates.json"
    path.write_text(json.dumps(cfg))
    manager = MarketDataUpdateManager(path, providers={"broken": Broken()})
    result = manager.run_once()["results"][0]
    assert result["status"] == "FAILED"
    assert "provider offline" in result["error"]
