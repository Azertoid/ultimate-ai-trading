"""Scheduled market-data refresh manager using public data endpoints.

Yahoo Finance chart data is treated as delayed/availability-dependent, not guaranteed
real-time. Binance public klines are used for configured crypto pairs. No API keys,
broker access, or order execution are used.
"""
from __future__ import annotations

import argparse
import json
import logging
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Protocol

from ultimate_ai.market_data import Candle, MarketDataStore

LOG = logging.getLogger("ultimate_ai.market_updates")


class Provider(Protocol):
    name: str
    def fetch(self, symbol: str, interval: str, lookback: str) -> list[Candle]: ...


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; UltimateAITrading/1.0)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


class YahooChartProvider:
    """Public Yahoo chart endpoint; availability, symbols and delays can vary."""
    name = "yahoo_chart"
    _intervals = {"1m": "1m", "5m": "5m", "15m": "15m",
                  "30m": "30m", "1h": "60m", "1d": "1d"}

    def fetch(self, symbol: str, interval: str, lookback: str = "5d") -> list[Candle]:
        if interval not in self._intervals:
            raise ValueError(f"Yahoo provider does not support interval {interval}")
        ticker = urllib.parse.quote(symbol, safe="")
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
               f"?range={urllib.parse.quote(lookback)}&interval={self._intervals[interval]}")
        payload = _get_json(url)
        chart = payload.get("chart", {})
        if chart.get("error"):
            raise RuntimeError(f"Yahoo provider error: {chart['error']}")
        results = chart.get("result") or []
        if not results:
            raise RuntimeError(f"No Yahoo data returned for {symbol}")
        result = results[0]
        timestamps = result.get("timestamp") or []
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        retrieved = datetime.now(timezone.utc)
        candles = []
        for i, stamp in enumerate(timestamps):
            values = [quote.get(key, [None] * len(timestamps))[i]
                      for key in ("open", "high", "low", "close")]
            if any(v is None for v in values):
                continue
            volume = (quote.get("volume") or [0] * len(timestamps))[i] or 0
            candles.append(Candle(
                symbol=symbol, interval=interval,
                timestamp=datetime.fromtimestamp(stamp, timezone.utc),
                open=float(values[0]), high=float(values[1]), low=float(values[2]),
                close=float(values[3]), volume=float(volume),
                source=self.name, observation_status="delayed",
                retrieved_at=retrieved))
        if not candles:
            raise RuntimeError(f"No usable OHLC candles returned for {symbol}")
        return candles


class BinanceKlinesProvider:
    """Public Binance spot klines; symbols must be Binance spot pairs."""
    name = "binance_public"
    _intervals = {"1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"}

    def fetch(self, symbol: str, interval: str, lookback: str = "5d") -> list[Candle]:
        if interval not in self._intervals:
            raise ValueError(f"Binance provider does not support interval {interval}")
        pair = symbol.upper().replace("-", "").replace("/", "")
        query = urllib.parse.urlencode({"symbol": pair, "interval": interval, "limit": 1000})
        payload = _get_json(f"https://api.binance.com/api/v3/klines?{query}")
        if not isinstance(payload, list):
            raise RuntimeError(f"Unexpected Binance response for {pair}: {payload}")
        retrieved = datetime.now(timezone.utc)
        return [Candle(
            symbol=symbol, interval=interval,
            timestamp=datetime.fromtimestamp(row[0] / 1000, timezone.utc),
            open=float(row[1]), high=float(row[2]), low=float(row[3]),
            close=float(row[4]), volume=float(row[5]), currency="USDT",
            source=self.name, observation_status="live", retrieved_at=retrieved)
            for row in payload]


DEFAULT_CONFIG = {
    "database": "data/market_data.db",
    "interval": "5m",
    "lookback": "5d",
    "refresh_seconds": 300,
    "max_retries": 3,
    "retry_backoff_seconds": 5,
    "symbols": [
        {"symbol": "XAUUSD=X", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "XAGUSD=X", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "PL=F", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "CL=F", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "NG=F", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "^GSPC", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "^IXIC", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "^GDAXI", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "EURUSD=X", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "GBPUSD=X", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "USDJPY=X", "provider": "yahoo_chart", "interval": "5m"},
        {"symbol": "BTCUSDT", "provider": "binance_public", "interval": "5m"},
        {"symbol": "ETHUSDT", "provider": "binance_public", "interval": "5m"}
    ]
}


class MarketDataUpdateManager:
    def __init__(self, config_path="config/market_data_updates.json", *,
                 store: MarketDataStore | None = None, providers=None):
        self.config_path = Path(config_path)
        self.config = self._load_config()
        self.store = store or MarketDataStore(self.config["database"])
        self.providers = providers or {
            "yahoo_chart": YahooChartProvider(),
            "binance_public": BinanceKlinesProvider(),
        }
        self._init_jobs_table()

    def _load_config(self):
        if not self.config_path.exists():
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
            return json.loads(json.dumps(DEFAULT_CONFIG))
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def _init_jobs_table(self):
        with self.store._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS market_update_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
                provider TEXT NOT NULL, interval TEXT NOT NULL,
                started_at TEXT NOT NULL, completed_at TEXT NOT NULL,
                status TEXT NOT NULL, inserted_rows INTEGER NOT NULL,
                error TEXT NOT NULL)""")

    def update_symbol(self, item: dict) -> dict:
        symbol, provider_name = item["symbol"], item["provider"]
        interval = item.get("interval", self.config["interval"])
        started = datetime.now(timezone.utc)
        result, error, succeeded = None, "", False
        for attempt in range(int(self.config["max_retries"])):
            try:
                provider = self.providers[provider_name]
                candles = provider.fetch(symbol, interval, self.config["lookback"])
                # Store ingestion validates OHLCV and records source/retrieval metadata.
                result = self.store.ingest(candles)
                if result["rejected_rows"] or result["status"] == "failed":
                    raise RuntimeError(f"Data quality rejected rows: {result['errors'][:3]}")
                if result["inserted_rows"] == 0 and result["duplicate_rows"] == 0:
                    raise RuntimeError("Provider returned no new usable candles")
                succeeded = True
                break
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                if attempt + 1 < int(self.config["max_retries"]):
                    time.sleep(int(self.config["retry_backoff_seconds"]) * (2 ** attempt))
        status = "SUCCESS" if succeeded else "FAILED"
        if succeeded:
            error = ""
        completed = datetime.now(timezone.utc)
        with self.store._connect() as db:
            db.execute("""INSERT INTO market_update_jobs
                (symbol,provider,interval,started_at,completed_at,status,inserted_rows,error)
                VALUES(?,?,?,?,?,?,?,?)""",
                (symbol, provider_name, interval, started.isoformat(), completed.isoformat(),
                 status, result["inserted_rows"] if result else 0, error))
        return {"symbol": symbol, "provider": provider_name, "interval": interval,
                "status": status, "inserted_rows": result["inserted_rows"] if result else 0,
                "error": error}

    def run_once(self) -> dict:
        results = [self.update_symbol(item) for item in self.config["symbols"]]
        return {"started_at": datetime.now(timezone.utc).isoformat(),
                "total": len(results),
                "successful": sum(r["status"] == "SUCCESS" for r in results),
                "failed": sum(r["status"] == "FAILED" for r in results),
                "results": results}

    def run_forever(self):
        delay = max(30, int(self.config["refresh_seconds"]))
        while True:
            report = self.run_once()
            LOG.info("Market refresh: %s successful, %s failed",
                     report["successful"], report["failed"])
            time.sleep(delay)


def main():
    parser = argparse.ArgumentParser(description="Refresh configured market data.")
    parser.add_argument("--config", default="config/market_data_updates.json")
    parser.add_argument("--once", action="store_true", help="Run one refresh cycle and exit.")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(message)s")
    manager = MarketDataUpdateManager(args.config)
    if args.once:
        print(json.dumps(manager.run_once(), indent=2))
    else:
        manager.run_forever()


if __name__ == "__main__":
    main()
