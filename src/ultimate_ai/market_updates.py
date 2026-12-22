"""Scheduled market-data refresh manager using public data endpoints.

Yahoo Finance data is availability-dependent and may be delayed. Binance public
spot klines are used only for explicitly configured Binance spot pairs. No API
keys, broker access, or order execution are used.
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

    def fetch(
        self, symbol: str, interval: str, lookback: str = "5d", *,
        start: datetime | None = None, end: datetime | None = None,
    ) -> list[Candle]: ...


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; UltimateAITrading/1.0)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _interval_seconds(interval: str) -> int:
    units = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
    try:
        return int(interval[:-1]) * units[interval[-1]]
    except (KeyError, ValueError, IndexError):
        raise ValueError(f"Unsupported candle interval: {interval}") from None


class YahooChartProvider:
    """Yahoo chart API with range-based initial backfill and timestamp-based refresh."""
    name = "yahoo_chart"
    _intervals = {"1m": "1m", "5m": "5m", "15m": "15m",
                  "30m": "30m", "1h": "60m", "1d": "1d"}

    def fetch(
        self, symbol: str, interval: str, lookback: str = "5d", *,
        start: datetime | None = None, end: datetime | None = None,
    ) -> list[Candle]:
        if interval not in self._intervals:
            raise ValueError(f"Yahoo provider does not support interval {interval}")
        ticker = urllib.parse.quote(symbol, safe="")
        query = {"interval": self._intervals[interval]}
        if start is None:
            query["range"] = lookback
        else:
            query["period1"] = str(int(_as_utc(start).timestamp()))
            query["period2"] = str(int(_as_utc(end or datetime.now(timezone.utc)).timestamp()))
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?"
               f"{urllib.parse.urlencode(query)}")
        payload = _get_json(url)
        chart = payload.get("chart", {})
        if chart.get("error"):
            raise RuntimeError(f"Yahoo provider error: {chart['error']}")
        results = chart.get("result") or []
        if not results:
            return [] if start is not None else _raise_no_data(symbol)
        result = results[0]
        timestamps = result.get("timestamp") or []
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        retrieved = datetime.now(timezone.utc)
        candles = []
        cutoff = retrieved - timedelta(seconds=10)
        for i, stamp in enumerate(timestamps):
            values = [quote.get(key, [None] * len(timestamps))[i]
                      for key in ("open", "high", "low", "close")]
            if any(v is None for v in values):
                continue
            candle_time = datetime.fromtimestamp(stamp, timezone.utc)
            # Intraday Yahoo timestamps represent candle-open time. Do not store
            # a candle until its full interval has elapsed; daily bars are session-based.
            if interval != "1d" and candle_time + timedelta(seconds=_interval_seconds(interval)) > cutoff:
                continue
            volume = (quote.get("volume") or [0] * len(timestamps))[i] or 0
            candles.append(Candle(
                symbol=symbol, interval=interval, timestamp=candle_time,
                open=float(values[0]), high=float(values[1]), low=float(values[2]),
                close=float(values[3]), volume=float(volume), source=self.name,
                observation_status="delayed", retrieved_at=retrieved))
        if not candles and start is None:
            raise RuntimeError(f"No usable OHLC candles returned for {symbol}")
        return candles


def _raise_no_data(symbol: str):
    raise RuntimeError(f"No Yahoo data returned for {symbol}")


class BinanceKlinesProvider:
    """Public Binance spot klines with bounded, paginated incremental retrieval."""
    name = "binance_public"
    _intervals = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h",
                  "6h", "8h", "12h", "1d", "3d", "1w", "1M"}

    def fetch(
        self, symbol: str, interval: str, lookback: str = "5d", *,
        start: datetime | None = None, end: datetime | None = None,
    ) -> list[Candle]:
        if interval not in self._intervals:
            raise ValueError(f"Binance provider does not support interval {interval}")
        pair = symbol.upper().replace("-", "").replace("/", "")
        end_time = _as_utc(end or datetime.now(timezone.utc))
        if start is None:
            # Initial backfill: derive the requested start from simple d/h/m lookbacks.
            amount, unit = int(lookback[:-1]), lookback[-1]
            seconds = amount * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
            start_time = end_time - timedelta(seconds=seconds)
        else:
            start_time = _as_utc(start)
        start_ms, end_ms = int(start_time.timestamp() * 1000), int(end_time.timestamp() * 1000)
        rows = []
        cursor = start_ms
        while cursor < end_ms:
            query = urllib.parse.urlencode({
                "symbol": pair, "interval": interval, "startTime": cursor,
                "endTime": end_ms, "limit": 1000,
            })
            payload = _get_json(f"https://api.binance.com/api/v3/klines?{query}")
            if not isinstance(payload, list):
                raise RuntimeError(f"Unexpected Binance response for {pair}: {payload}")
            if not payload:
                break
            rows.extend(payload)
            next_cursor = int(payload[-1][0]) + 1
            if next_cursor <= cursor or len(payload) < 1000:
                break
            cursor = next_cursor
        retrieved = datetime.now(timezone.utc)
        # Binance row[6] is candle close time in milliseconds. Only persist closed bars.
        closed_rows = [row for row in rows if int(row[6]) < int(retrieved.timestamp() * 1000) - 10000]
        return [Candle(
            symbol=symbol, interval=interval,
            timestamp=datetime.fromtimestamp(row[0] / 1000, timezone.utc),
            open=float(row[1]), high=float(row[2]), low=float(row[3]),
            close=float(row[4]), volume=float(row[5]), currency="USDT",
            source=self.name, observation_status="live", retrieved_at=retrieved)
            for row in closed_rows]


DEFAULT_CONFIG = {
    "database": "data/market_data.db", "interval": "5m", "lookback": "5d",
    "refresh_seconds": 300, "max_retries": 3, "retry_backoff_seconds": 5,
    "incremental_overlap_candles": 2,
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
        {"symbol": "ETHUSDT", "provider": "binance_public", "interval": "5m"},
    ],
}


class MarketDataUpdateManager:
    def __init__(self, config_path="config/market_data_updates.json", *,
                 store: MarketDataStore | None = None, providers=None):
        self.config_path = Path(config_path)
        self.config = self._load_config()
        self.store = store or MarketDataStore(self.config["database"])
        self.providers = providers or {
            "yahoo_chart": YahooChartProvider(), "binance_public": BinanceKlinesProvider(),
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

    def _latest_timestamp(self, symbol: str, interval: str, provider_name: str) -> datetime | None:
        # market_bars is the canonical store table. Source is included because the
        # table's uniqueness key and provenance are source-specific.
        with self.store._connect() as db:
            row = db.execute(
                "SELECT MAX(timestamp) FROM market_bars WHERE symbol=? AND interval=? AND source=?",
                (symbol, interval, provider_name),
            ).fetchone()
        if not row or not row[0]:
            return None
        value = datetime.fromisoformat(row[0].replace("Z", "+00:00"))
        return _as_utc(value)

    def update_symbol(self, item: dict) -> dict:
        symbol, provider_name = item["symbol"], item["provider"]
        interval = item.get("interval", self.config["interval"])
        started = datetime.now(timezone.utc)
        result, error, succeeded = None, "", False
        status = "FAILED"
        latest = self._latest_timestamp(symbol, interval, provider_name)
        overlap = max(0, int(self.config.get("incremental_overlap_candles", 2)))
        fetch_start = None
        if latest is not None:
            fetch_start = latest - timedelta(seconds=_interval_seconds(interval) * overlap)
        for attempt in range(max(1, int(self.config["max_retries"]))):
            try:
                provider = self.providers[provider_name]
                # Preserve compatibility with existing/custom providers that
                # implement the original three-argument fetch() interface.
                # Initial backfills do not need incremental keyword arguments.
                if fetch_start is None:
                    candles = provider.fetch(symbol, interval, self.config["lookback"])
                else:
                    candles = provider.fetch(
                        symbol, interval, self.config["lookback"],
                        start=fetch_start, end=datetime.now(timezone.utc),
                    )
                if not candles:
                    if latest is not None:
                        status, succeeded = "NO_NEW_DATA", True
                        break
                    raise RuntimeError("Provider returned no usable candles for initial backfill")
                result = self.store.ingest(candles)
                if result["rejected_rows"] or result["status"] == "failed":
                    raise RuntimeError(f"Data quality rejected rows: {result['errors'][:3]}")
                if result["inserted_rows"] == 0 and result["duplicate_rows"] == 0:
                    if latest is not None:
                        status, succeeded = "NO_NEW_DATA", True
                        break
                    raise RuntimeError("Provider returned no new usable candles")
                status, succeeded = "SUCCESS", True
                break
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                if attempt + 1 < max(1, int(self.config["max_retries"])):
                    time.sleep(int(self.config["retry_backoff_seconds"]) * (2 ** attempt))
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
        successful = sum(r["status"] in {"SUCCESS", "NO_NEW_DATA"} for r in results)
        return {"started_at": datetime.now(timezone.utc).isoformat(),
                "total": len(results), "successful": successful,
                "failed": sum(r["status"] == "FAILED" for r in results), "results": results}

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
