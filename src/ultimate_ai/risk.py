"""Deterministic broker-independent risk gate for paper-trading proposals."""
from dataclasses import dataclass
from math import isfinite
from typing import Literal

Side = Literal["LONG", "SHORT"]

@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    symbol: str
    side: Side
    quantity: float
    planned_risk: float
    risk_fraction: float
    notional: float
    reason: str

class RiskEngine:
    TARGET_RISK_FRACTION = 0.005
    HARD_MAX_RISK_FRACTION = 0.01
    DAILY_LOSS_LIMIT_FRACTION = 0.03
    MAX_GROSS_EXPOSURE_MULTIPLE = 1.0

    @staticmethod
    def _positive(name, value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be finite and positive.") from None
        if not isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive.")
        return value

    def evaluate(self, *, symbol, side, entry, stop, equity,
                 gross_exposure=0.0, daily_pnl=0.0):
        """Size a proposed simulated trade.

        daily_pnl must include today's realized + marked unrealized P&L.
        gross_exposure is the sum of absolute marked notionals of open positions.
        """
        symbol = str(symbol).strip().upper()
        if not symbol:
            raise ValueError("symbol cannot be empty.")
        if side not in ("LONG", "SHORT"):
            raise ValueError("side must be LONG or SHORT.")
        entry = self._positive("entry", entry)
        stop = self._positive("stop", stop)
        equity = self._positive("equity", equity)
        gross_exposure, daily_pnl = float(gross_exposure), float(daily_pnl)
        if not isfinite(gross_exposure) or gross_exposure < 0:
            raise ValueError("gross_exposure must be finite and non-negative.")
        if not isfinite(daily_pnl):
            raise ValueError("daily_pnl must be finite.")
        if side == "LONG" and stop >= entry:
            raise ValueError("LONG stop must be below entry.")
        if side == "SHORT" and stop <= entry:
            raise ValueError("SHORT stop must be above entry.")
        if daily_pnl <= -(equity * self.DAILY_LOSS_LIMIT_FRACTION):
            return self._reject(symbol, side, "Daily loss limit reached.")
        risk_per_unit = abs(entry - stop)
        risk_budget = equity * min(self.TARGET_RISK_FRACTION,
                                   self.HARD_MAX_RISK_FRACTION)
        qty_by_risk = risk_budget / risk_per_unit
        remaining_gross = max(0.0, equity * self.MAX_GROSS_EXPOSURE_MULTIPLE
                              - gross_exposure)
        quantity = min(qty_by_risk, remaining_gross / entry)
        if quantity <= 0:
            return self._reject(symbol, side, "Gross exposure limit reached.")
        planned_risk = quantity * risk_per_unit
        fraction = planned_risk / equity
        if fraction > self.HARD_MAX_RISK_FRACTION + 1e-12:
            return self._reject(symbol, side, "Hard per-trade risk limit exceeded.")
        return RiskDecision(True, symbol, side, quantity, planned_risk, fraction,
                            quantity * entry,
                            "Approved by deterministic paper-trading risk gate.")

    @staticmethod
    def _reject(symbol, side, reason):
        return RiskDecision(False, symbol, side, 0.0, 0.0, 0.0, 0.0, reason)
