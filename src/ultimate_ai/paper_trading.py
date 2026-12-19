"""SQLite paper-trading engine with risk gate, append-only event ledger and snapshots.

Simulation only. No broker, exchange or live-order connectivity is provided.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path

from .risk import RiskEngine


class PaperTradingEngine:
    STARTING_CAPITAL = 10_000.0

    def __init__(self, database="data/paper_trading.db", *, risk_engine=None):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.risk_engine = risk_engine or RiskEngine()
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL, side TEXT NOT NULL, entry REAL NOT NULL,
                stop REAL NOT NULL, quantity REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN', exit_price REAL, pnl REAL,
                opened_at TEXT NOT NULL, closed_at TEXT, last_price REAL
            )""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(trades)")}
            if "last_price" not in columns:
                db.execute("ALTER TABLE trades ADD COLUMN last_price REAL")
            db.execute("""CREATE TABLE IF NOT EXISTS account_state (
                id INTEGER PRIMARY KEY CHECK (id=1),
                starting_capital REAL NOT NULL,
                created_at TEXT NOT NULL
            )""")
            db.execute("""INSERT OR IGNORE INTO account_state
                (id, starting_capital, created_at) VALUES (1, ?, ?)""",
                (self.STARTING_CAPITAL, datetime.now(timezone.utc).isoformat()))
            db.execute("""CREATE TABLE IF NOT EXISTS ledger_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                trade_id INTEGER,
                event_time TEXT NOT NULL,
                details_json TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS equity_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_time TEXT NOT NULL,
                starting_capital REAL NOT NULL,
                cash_equity REAL NOT NULL,
                account_equity REAL NOT NULL,
                realized_pnl REAL NOT NULL,
                unrealized_pnl REAL NOT NULL,
                daily_pnl REAL NOT NULL,
                gross_exposure REAL NOT NULL,
                open_positions INTEGER NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_ledger_trade ON ledger_events(trade_id, id)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_time ON equity_snapshots(snapshot_time)")

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _valid_price(value, name):
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be finite and positive.") from None
        if not isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive.")
        return value

    @staticmethod
    def _trade_pnl(row, mark):
        direction = 1.0 if row["side"] == "LONG" else -1.0
        return (mark - row["entry"]) * row["quantity"] * direction

    def _starting_capital(self, db):
        row = db.execute("SELECT starting_capital FROM account_state WHERE id=1").fetchone()
        return float(row[0])

    def _account_values(self, db, *, now=None):
        now = now or datetime.now(timezone.utc)
        today = now.date().isoformat()
        starting = self._starting_capital(db)
        realized = db.execute("SELECT COALESCE(SUM(pnl),0) FROM trades WHERE status='CLOSED'").fetchone()[0]
        realized_today = db.execute(
            "SELECT COALESCE(SUM(pnl),0) FROM trades WHERE status='CLOSED' AND substr(closed_at,1,10)=?", (today,)
        ).fetchone()[0]
        open_rows = db.execute(
            "SELECT id,symbol,side,entry,quantity,opened_at,last_price FROM trades WHERE status='OPEN'"
        ).fetchall()
        unrealized = unrealized_today = gross_exposure = 0.0
        for row in open_rows:
            mark = row["last_price"] if row["last_price"] is not None else row["entry"]
            pnl = self._trade_pnl(row, mark)
            unrealized += pnl
            # Conservative until a true start-of-day equity baseline is established.
            unrealized_today += pnl
            gross_exposure += abs(mark * row["quantity"])
        equity = starting + float(realized) + unrealized
        return {
            "starting_capital": starting,
            "realized_pnl": float(realized), "realized_today": float(realized_today),
            "unrealized_pnl": float(unrealized), "unrealized_today": float(unrealized_today),
            "daily_pnl": float(realized_today) + float(unrealized_today),
            "gross_exposure": float(gross_exposure), "equity": float(equity),
            "cash_equity": starting + float(realized), "open_positions": len(open_rows),
        }

    def _record_event(self, db, event_type, trade_id, now, details):
        db.execute("INSERT INTO ledger_events(event_type,trade_id,event_time,details_json) VALUES(?,?,?,?)",
                   (event_type, trade_id, now.isoformat(), json.dumps(details, sort_keys=True, allow_nan=False)))

    def _snapshot(self, db, now):
        a = self._account_values(db, now=now)
        db.execute("""INSERT INTO equity_snapshots
            (snapshot_time,starting_capital,cash_equity,account_equity,realized_pnl,
             unrealized_pnl,daily_pnl,gross_exposure,open_positions)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (now.isoformat(), a["starting_capital"], a["cash_equity"], a["equity"],
             a["realized_pnl"], a["unrealized_pnl"], a["daily_pnl"],
             a["gross_exposure"], a["open_positions"]))

    def open_trade(self, symbol, side, entry, stop):
        symbol, side = str(symbol).upper().strip(), str(side).upper().strip()
        entry, stop = self._valid_price(entry, "entry"), self._valid_price(stop, "stop")
        if not symbol or side not in ("LONG", "SHORT"):
            raise ValueError("Invalid symbol or side.")
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            account = self._account_values(db, now=now)
            decision = self.risk_engine.evaluate(
                symbol=symbol, side=side, entry=entry, stop=stop,
                equity=account["equity"], gross_exposure=account["gross_exposure"],
                daily_pnl=account["daily_pnl"])
            if not decision.approved:
                raise PermissionError(decision.reason)
            cur = db.execute("""INSERT INTO trades
                (symbol,side,entry,stop,quantity,status,opened_at,last_price)
                VALUES(?,?,?,?,?,'OPEN',?,?)""",
                (symbol, side, entry, stop, decision.quantity, now.isoformat(), entry))
            trade_id = cur.lastrowid
            self._record_event(db, "TRADE_OPENED", trade_id, now, {
                "symbol": symbol, "side": side, "entry": entry, "stop": stop,
                "quantity": decision.quantity, "planned_risk": decision.planned_risk,
                "risk_fraction": decision.risk_fraction, "mode": "PAPER ONLY"})
            self._snapshot(db, now)
        return {"trade_id": trade_id, "symbol": decision.symbol, "side": decision.side,
                "entry": entry, "stop": stop, "quantity": round(decision.quantity, 8),
                "planned_risk": round(decision.planned_risk, 2),
                "risk_fraction": round(decision.risk_fraction, 6),
                "notional": round(decision.notional, 2),
                "account_equity": round(account["equity"], 2), "mode": "PAPER ONLY"}

    def mark_price(self, trade_id, market_price):
        market_price = self._valid_price(market_price, "market_price")
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute("UPDATE trades SET last_price=? WHERE id=? AND status='OPEN'", (market_price, trade_id))
            if cur.rowcount != 1:
                raise ValueError("Open trade not found.")
            self._record_event(db, "POSITION_MARKED", trade_id, now, {"market_price": market_price})
            self._snapshot(db, now)
        return self.summary()

    def close_trade(self, trade_id, exit_price):
        exit_price = self._valid_price(exit_price, "exit_price")
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            trade = db.execute("SELECT * FROM trades WHERE id=? AND status='OPEN'", (trade_id,)).fetchone()
            if trade is None:
                raise ValueError("Open trade not found.")
            pnl = self._trade_pnl(trade, exit_price)
            db.execute("UPDATE trades SET status='CLOSED',exit_price=?,last_price=?,pnl=?,closed_at=? WHERE id=?",
                       (exit_price, exit_price, pnl, now.isoformat(), trade_id))
            self._record_event(db, "TRADE_CLOSED", trade_id, now,
                               {"exit_price": exit_price, "realized_pnl": pnl})
            self._snapshot(db, now)
        return {"trade_id": trade_id, "symbol": trade["symbol"], "pnl": round(pnl, 2)}

    def history(self):
        with self._connect() as db:
            rows = db.execute("SELECT id,symbol,side,entry,stop,quantity,status,exit_price,pnl,opened_at,closed_at,last_price FROM trades ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def ledger_history(self, limit=500):
        if not isinstance(limit, int) or limit < 1 or limit > 10000:
            raise ValueError("limit must be an integer between 1 and 10000")
        with self._connect() as db:
            rows = db.execute("SELECT id,event_type,trade_id,event_time,details_json FROM ledger_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "details": json.loads(r["details_json"])} for r in rows]

    def equity_snapshots(self, limit=500):
        if not isinstance(limit, int) or limit < 1 or limit > 10000:
            raise ValueError("limit must be an integer between 1 and 10000")
        with self._connect() as db:
            rows = db.execute("SELECT * FROM equity_snapshots ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def reconcile(self):
        """Recompute account values from persisted trades and report basic integrity."""
        with self._connect() as db:
            a = self._account_values(db)
            invalid = db.execute("""SELECT COUNT(*) FROM trades WHERE
                (status='OPEN' AND (closed_at IS NOT NULL OR pnl IS NOT NULL)) OR
                (status='CLOSED' AND (closed_at IS NULL OR exit_price IS NULL OR pnl IS NULL)) OR
                status NOT IN ('OPEN','CLOSED')""").fetchone()[0]
            events_without_trade = db.execute("""SELECT COUNT(*) FROM ledger_events e
                LEFT JOIN trades t ON t.id=e.trade_id WHERE e.trade_id IS NOT NULL AND t.id IS NULL""").fetchone()[0]
            latest = db.execute("SELECT account_equity FROM equity_snapshots ORDER BY id DESC LIMIT 1").fetchone()
        snapshot_matches = None if latest is None else abs(float(latest[0]) - a["equity"]) < 0.01
        return {"ok": invalid == 0 and events_without_trade == 0,
                "invalid_trade_rows": int(invalid), "orphan_ledger_events": int(events_without_trade),
                "latest_snapshot_matches_current_equity": snapshot_matches,
                "starting_capital": a["starting_capital"], "cash_equity": a["cash_equity"],
                "account_equity": a["equity"], "realized_pnl": a["realized_pnl"],
                "unrealized_pnl": a["unrealized_pnl"], "gross_exposure": a["gross_exposure"],
                "open_positions": a["open_positions"]}

    def summary(self):
        with self._connect() as db:
            a = self._account_values(db)
            closed = db.execute("SELECT COUNT(*) FROM trades WHERE status='CLOSED'").fetchone()[0]
            ledger_count = db.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]
            snapshot_count = db.execute("SELECT COUNT(*) FROM equity_snapshots").fetchone()[0]
        return {"starting_capital": a["starting_capital"],
                "cash_equity": round(a["cash_equity"], 2), "account_equity": round(a["equity"], 2),
                "realized_pnl": round(a["realized_pnl"], 2),
                "unrealized_pnl": round(a["unrealized_pnl"], 2),
                "daily_pnl": round(a["daily_pnl"], 2), "gross_exposure": round(a["gross_exposure"], 2),
                "closed_trades": closed, "open_trades": a["open_positions"],
                "ledger_events": ledger_count, "equity_snapshots": snapshot_count,
                "mode": "PAPER ONLY"}
