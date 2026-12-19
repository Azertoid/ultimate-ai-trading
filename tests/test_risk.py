import pytest
from ultimate_ai.risk import RiskEngine

@pytest.fixture
def risk():
    return RiskEngine()

def test_sizes_at_half_percent_risk(risk):
    d = risk.evaluate(symbol="xauusd", side="LONG", entry=2000, stop=1990, equity=10000)
    assert d.approved and d.symbol == "XAUUSD"
    assert d.planned_risk == pytest.approx(50)
    assert d.risk_fraction == pytest.approx(.005)
    assert d.notional <= 10000

def test_short_trade_sizing(risk):
    d = risk.evaluate(symbol="EURUSD", side="SHORT", entry=1.1, stop=1.11, equity=10000)
    assert d.approved and d.planned_risk == pytest.approx(50)

def test_bad_stop_direction_rejected(risk):
    with pytest.raises(ValueError):
        risk.evaluate(symbol="XAUUSD", side="LONG", entry=2000, stop=2001, equity=10000)

def test_daily_loss_stop(risk):
    d = risk.evaluate(symbol="XAUUSD", side="LONG", entry=2000, stop=1990,
                      equity=10000, daily_pnl=-300)
    assert not d.approved and d.quantity == 0

def test_remaining_exposure_caps_size(risk):
    d = risk.evaluate(symbol="XAUUSD", side="LONG", entry=2000, stop=1990,
                      equity=10000, gross_exposure=9000)
    assert d.approved and d.notional == pytest.approx(1000)

def test_full_exposure_rejects(risk):
    d = risk.evaluate(symbol="XAUUSD", side="LONG", entry=2000, stop=1990,
                      equity=10000, gross_exposure=10000)
    assert not d.approved

@pytest.mark.parametrize("field,value", [
    ("entry", 0), ("entry", float("nan")), ("stop", float("inf")), ("equity", -1)
])
def test_invalid_numeric_inputs(risk, field, value):
    args = dict(symbol="XAUUSD", side="LONG", entry=2000, stop=1990, equity=10000)
    args[field] = value
    with pytest.raises(ValueError):
        risk.evaluate(**args)
