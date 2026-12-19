
from dataclasses import dataclass, field
from datetime import datetime, timezone

@dataclass
class Agent:
    name: str
    department: str
    purpose: str

@dataclass
class PaperAccount:
    starting_equity: float = 10_000.0
    cash: float = 10_000.0
    positions: dict = field(default_factory=dict)
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    @property
    def equity(self):
        return self.cash + sum(p.get("market_value", 0.0) for p in self.positions.values())
