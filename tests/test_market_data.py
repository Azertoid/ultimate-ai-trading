from datetime import datetime, timezone, timedelta
import pytest

from ultimate_ai.market_data import Candle, MarketDataStore, parse_timestamp


def candle(ts, **kw):
    base = dict(symbol="xauusd", interval="1h",
                timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=ts),
                open=100, high=105, low=95, close=102, volume=10,
                source="unit-test", observation_status="historical")
    base.update(kw)
    return Candle(**base)


def test_ingest_normalizes_and_retrieves_sorted_bars(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    result = store.ingest([candle(1), candle(0)])
    assert result["inserted_rows"] == 2
    bars = store.get_bars("XAUUSD", "1h")
    assert [b["timestamp"] for b in bars] == sorted(b["timestamp"] for b in bars)
    assert bars[0]["symbol"] == "XAUUSD"


def test_duplicate_rows_are_not_inserted_twice(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    result = store.ingest([candle(0), candle(0)])
    assert result["inserted_rows"] == 1
    assert result["duplicate_rows"] == 1


def test_invalid_ohlc_is_rejected_and_reported(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    result = store.ingest([candle(0, high=99)])
    assert result["rejected_rows"] == 1
    assert result["inserted_rows"] == 0
    assert result["status"] == "failed"


def test_rejects_naive_candle_datetime(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    bad = candle(0, timestamp=datetime(2026, 1, 1))
    assert store.ingest([bad])["rejected_rows"] == 1


def test_quality_report_flags_potential_gap_but_warns_about_market_closures(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    store.ingest([candle(0), candle(3)])
    report = store.quality_report("XAUUSD", "1h")
    assert report["potential_gap_count"] == 1
    assert "market closures" in report["gaps"][0]["note"]


def test_quality_report_no_data(tmp_path):
    report = MarketDataStore(tmp_path / "m.db").quality_report("BTCUSD", "1d")
    assert report["status"] == "NO_DATA"


def test_csv_import_with_local_timezone_and_bad_row(tmp_path):
    csv_path = tmp_path / "prices.csv"
    csv_path.write_text(
        "time,o,h,l,c,v\n2026-01-01 01:00:00,100,105,95,102,20\nbad,1,2,0.5,1.5,0\n",
        encoding="utf-8")
    store = MarketDataStore(tmp_path / "m.db")
    result = store.ingest_csv(csv_path, symbol="XAUUSD", interval="1h",
        source="user-csv", source_timezone="Africa/Tunis",
        columns={"timestamp":"time","open":"o","high":"h","low":"l","close":"c","volume":"v"})
    assert result["inserted_rows"] == 1
    assert result["rejected_rows"] == 1
    bar = store.get_bars("XAUUSD", "1h")[0]
    assert bar["timestamp"].endswith("+00:00")


def test_parse_timestamp_epoch_and_naive_timezone():
    assert parse_timestamp("2026-01-01T00:00:00Z").tzinfo is not None
    local = parse_timestamp("2026-01-01 01:00:00", "Africa/Tunis")
    assert local.hour == 0


def test_limits_and_unknown_interval(tmp_path):
    store = MarketDataStore(tmp_path / "m.db")
    with pytest.raises(ValueError):
        store.get_bars("XAUUSD", "1h", limit=0)
    with pytest.raises(ValueError):
        store.quality_report("XAUUSD", "3m")
