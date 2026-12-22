from datetime import UTC, datetime, timedelta

from app.engines.spot_futures_engine import SpotFuturesEngine


def test_insufficient_samples_are_rejected():
    engine = SpotFuturesEngine(min_samples=8)
    now = datetime.now(UTC)
    for index in range(3):
        engine.ingest("spot", "BTCUSDT", 100 + index, now + timedelta(seconds=index))
        engine.ingest("futures", "BTCUSDT", 101 + index, now + timedelta(seconds=index))
    assert engine.analyze("BTCUSDT")["leader"] == "insufficient_data"


def test_spot_leads_lagged_futures():
    engine = SpotFuturesEngine(min_samples=8)
    now = datetime.now(UTC) - timedelta(seconds=20)
    pattern = [100, 101, 100.5, 102, 101.2, 103, 102, 104, 103, 105, 104, 106]
    delayed = [100, 100, *pattern[:-2]]
    for index, (spot, futures) in enumerate(zip(pattern, delayed, strict=True)):
        stamp = now + timedelta(seconds=index)
        engine.ingest("spot", "BTCUSDT", spot, stamp)
        engine.ingest("futures", "BTCUSDT", futures, stamp)
    result = engine.analyze("BTCUSDT", 60)
    assert result["leader"] == "spot_leads"
    assert result["sample_count"] == 12
    assert result["correlation"] > 0.8
    assert result["basis"] is not None
