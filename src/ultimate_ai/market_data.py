"""Historical market-data storage, CSV ingestion and quality checks.

This module deliberately does not claim to provide live prices. It accepts
historical/delayed observations supplied by CSV or another explicitly
implemented adapter, and preserves source/retrieval metadata.
"""
from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from math import isfinite
from typing import Iterable
from zoneinfo import ZoneInfo


_INTERVAL_SECONDS = {
    "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
    "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
}


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Datetime must be timezone-aware.")
    return value.astimezone(timezone.utc).isoformat()


def parse_timestamp(value: str | int | float | datetime, source_timezone: str = "UTC") -> datetime:
    """Parse ISO-8601 or Unix seconds and return an aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
    else:
        raw = str(value).strip()
        try:
            dt = datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except ValueError:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(source_timezone))
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class Candle:
    symbol: str
    interval: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    currency: str = "USD"
    source: str = "unknown"
    observation_status: str = "historical"
    retrieved_at: datetime | None = None

    def normalized(self) -> "Candle":
        symbol = self.symbol.strip().upper()
        interval = self.interval.strip().lower()
        if not symbol:
            raise ValueError("symbol cannot be empty")
        if interval not in _INTERVAL_SECONDS:
            raise ValueError(f"Unsupported interval: {interval}")
        if self.observation_status not in {"historical", "delayed", "live"}:
            raise ValueError("observation_status must be historical, delayed or live")
        if not self.source.strip():
            raise ValueError("source cannot be empty")
        if not self.currency.strip():
            raise ValueError("currency cannot be empty")
        values = [float(self.open), float(self.high), float(self.low),
                  float(self.close), float(self.volume)]
        if not all(isfinite(v) for v in values):
            raise ValueError("OHLCV values must be finite")
        o, h, l, c, v = values
        if min(o, h, l, c) <= 0 or v < 0:
            raise ValueError("prices must be positive and volume non-negative")
        if h < max(o, c, l) or l > min(o, c, h):
            raise ValueError("Invalid OHLC relationship")
        ts = self.timestamp
        if ts.tzinfo is None:
            raise ValueError("Candle timestamp must be timezone-aware")
        retrieved = self.retrieved_at or datetime.now(timezone.utc)
        if retrieved.tzinfo is None:
            raise ValueError("retrieved_at must be timezone-aware")
        return Candle(symbol, interval, ts.astimezone(timezone.utc),
                      o, h, l, c, v, self.currency.strip().upper(),
                      self.source.strip(), self.observation_status,
                      retrieved.astimezone(timezone.utc))


class MarketDataStore:
    """SQLite store for normalized OHLCV bars and ingestion provenance."""

    def __init__(self, database: str | Path = "data/market_data.db"):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS market_bars (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL, interval TEXT NOT NULL, timestamp TEXT NOT NULL,
                open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
                close REAL NOT NULL, volume REAL NOT NULL, currency TEXT NOT NULL,
                source TEXT NOT NULL, observation_status TEXT NOT NULL,
                retrieved_at TEXT NOT NULL,
                UNIQUE(symbol, interval, timestamp, source)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS ingestion_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL, symbol TEXT NOT NULL, interval TEXT NOT NULL,
                started_at TEXT NOT NULL, completed_at TEXT NOT NULL,
                input_rows INTEGER NOT NULL, inserted_rows INTEGER NOT NULL,
                rejected_rows INTEGER NOT NULL, duplicate_rows INTEGER NOT NULL,
                status TEXT NOT NULL, details_json TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_bars_lookup ON market_bars(symbol, interval, timestamp)")

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def ingest(self, candles: Iterable[Candle]) -> dict:
        started = datetime.now(timezone.utc)
        accepted, errors, duplicates = [], [], 0
        seen = set()
        input_rows = 0
        source = symbol = interval = "unknown"
        for index, candle in enumerate(candles, start=1):
            input_rows += 1
            try:
                item = candle.normalized()
                source, symbol, interval = item.source, item.symbol, item.interval
                key = (item.symbol, item.interval, _utc_iso(item.timestamp), item.source)
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                accepted.append(item)
            except Exception as exc:
                errors.append({"row": index, "error": str(exc)})
        inserted = 0
        with self._connect() as db:
            for item in accepted:
                cur = db.execute("""INSERT OR IGNORE INTO market_bars
                    (symbol,interval,timestamp,open,high,low,close,volume,currency,
                     source,observation_status,retrieved_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (item.symbol, item.interval, _utc_iso(item.timestamp), item.open,
                     item.high, item.low, item.close, item.volume, item.currency,
                     item.source, item.observation_status, _utc_iso(item.retrieved_at)))
                if cur.rowcount == 0:
                    duplicates += 1
                else:
                    inserted += 1
            completed = datetime.now(timezone.utc)
            status = "completed" if not errors else ("partial" if inserted else "failed")
            cur = db.execute("""INSERT INTO ingestion_runs
                (source,symbol,interval,started_at,completed_at,input_rows,inserted_rows,
                 rejected_rows,duplicate_rows,status,details_json)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (source, symbol, interval, _utc_iso(started), _utc_iso(completed),
                 input_rows, inserted, len(errors), duplicates, status,
                 json.dumps({"errors": errors}, sort_keys=True)))
            run_id = cur.lastrowid
        return {"run_id": run_id, "input_rows": input_rows, "inserted_rows": inserted,
                "rejected_rows": len(errors), "duplicate_rows": duplicates,
                "status": status, "errors": errors}

    def ingest_csv(self, path: str | Path, *, symbol: str, interval: str,
                   source: str, source_timezone: str = "UTC",
                   observation_status: str = "historical",
                   columns: dict | None = None) -> dict:
        """Import CSV columns timestamp,open,high,low,close[,volume]."""
        mapping = {"timestamp": "timestamp", "open": "open", "high": "high",
                   "low": "low", "close": "close", "volume": "volume"}
        if columns:
            mapping.update(columns)
        retrieved = datetime.now(timezone.utc)
        candles = []
        row_errors = []
        with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            required = [mapping[k] for k in ("timestamp", "open", "high", "low", "close")]
            missing = [c for c in required if c not in (reader.fieldnames or [])]
            if missing:
                raise ValueError(f"CSV missing required columns: {missing}")
            for line, row in enumerate(reader, start=2):
                try:
                    volume = float(row[mapping["volume"]]) if mapping["volume"] in row and row[mapping["volume"]] else 0.0
                    candles.append(Candle(
                        symbol, interval, parse_timestamp(row[mapping["timestamp"]], source_timezone),
                        float(row[mapping["open"]]), float(row[mapping["high"]]),
                        float(row[mapping["low"]]), float(row[mapping["close"]]), volume,
                        source=source, observation_status=observation_status,
                        retrieved_at=retrieved))
                except Exception as exc:
                    row_errors.append({"row": line, "error": str(exc)})
        result = self.ingest(candles)
        # CSV parse errors are persisted in the run record and reflected in result.
        if row_errors:
            result["rejected_rows"] += len(row_errors)
            result["errors"].extend(row_errors)
            result["status"] = "partial" if result["inserted_rows"] else "failed"
            with self._connect() as db:
                db.execute("""UPDATE ingestion_runs SET rejected_rows=?,status=?,details_json=?
                    WHERE id=?""",
                    (result["rejected_rows"], result["status"],
                     json.dumps({"errors": result["errors"]}, sort_keys=True), result["run_id"]))
        result["input_rows"] += len(row_errors)
        return result

    def get_bars(self, symbol: str, interval: str, *, start: datetime | None = None,
                 end: datetime | None = None, limit: int = 10000) -> list[dict]:
        if not isinstance(limit, int) or limit < 1 or limit > 1_000_000:
            raise ValueError("limit must be an integer between 1 and 1000000")
        clauses, params = ["symbol=?", "interval=?"], [symbol.strip().upper(), interval.lower()]
        if start:
            clauses.append("timestamp>=?")
            params.append(_utc_iso(start))
        if end:
            clauses.append("timestamp<=?")
            params.append(_utc_iso(end))
        params.append(limit)
        with self._connect() as db:
            rows = db.execute(f"""SELECT * FROM market_bars WHERE {' AND '.join(clauses)}
                ORDER BY timestamp ASC LIMIT ?""", params).fetchall()
        return [dict(row) for row in rows]

    def quality_report(self, symbol: str, interval: str, *, now: datetime | None = None) -> dict:
        symbol, interval = symbol.strip().upper(), interval.lower()
        if interval not in _INTERVAL_SECONDS:
            raise ValueError(f"Unsupported interval: {interval}")
        with self._connect() as db:
            rows = db.execute("""SELECT timestamp,open,high,low,close,volume,source
                FROM market_bars WHERE symbol=? AND interval=? ORDER BY timestamp""",
                (symbol, interval)).fetchall()
        if not rows:
            return {"symbol": symbol, "interval": interval, "bars": 0,
                    "status": "NO_DATA", "gaps": [], "invalid_rows": 0}
        timestamps = [datetime.fromisoformat(row["timestamp"]) for row in rows]
        seconds = _INTERVAL_SECONDS[interval]
        gaps = []
        for previous, current in zip(timestamps, timestamps[1:]):
            delta = (current - previous).total_seconds()
            if delta > seconds * 1.5:
                missing = max(0, int(delta // seconds) - 1)
                gaps.append({"after": _utc_iso(previous), "before": _utc_iso(current),
                             "elapsed_seconds": delta, "estimated_missing_intervals": missing,
                             "note": "Potential gap; market closures may explain it."})
        latest = timestamps[-1]
        now = now or datetime.now(timezone.utc)
        age_seconds = max(0.0, (now.astimezone(timezone.utc) - latest).total_seconds())
        return {"symbol": symbol, "interval": interval, "bars": len(rows),
                "first_timestamp": _utc_iso(timestamps[0]), "latest_timestamp": _utc_iso(latest),
                "age_seconds": age_seconds, "observation_statuses": self._statuses(symbol, interval),
                "potential_gap_count": len(gaps), "gaps": gaps,
                "invalid_rows": 0, "status": "OK" if not gaps else "GAPS_REVIEW"}

    def _statuses(self, symbol, interval):
        with self._connect() as db:
            rows = db.execute("""SELECT observation_status,COUNT(*) AS n FROM market_bars
                WHERE symbol=? AND interval=? GROUP BY observation_status""", (symbol, interval)).fetchall()
        return {r["observation_status"]: r["n"] for r in rows}

    def ingestion_history(self, limit: int = 100):
        if not isinstance(limit, int) or limit < 1 or limit > 10000:
            raise ValueError("limit must be between 1 and 10000")
        with self._connect() as db:
            rows = db.execute("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
