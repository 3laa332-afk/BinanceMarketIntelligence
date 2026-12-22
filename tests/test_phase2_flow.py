from datetime import UTC, datetime

from app.engines.derivatives_state_engine import describe_derivatives
from app.engines.large_trade_engine import LargeTradeEngine
from app.engines.liquidation_engine import LiquidationEngine
from app.models.market import LiquidationEvent, NormalizedTrade


def trade(size, side="buy"):
    return NormalizedTrade(
        market_type="spot",
        symbol="BTCUSDT",
        event_time=datetime.now(UTC),
        receive_time=datetime.now(UTC),
        source="fixture",
        trade_id=int(size),
        price=100,
        quantity=size / 100,
        quote_quantity=size,
        max_quote_quantity=size,
        side=side,
    )


def test_large_trade_dynamic_threshold_and_cluster():
    engine = LargeTradeEngine()
    for index in range(20):
        assert engine.ingest(trade(1000 + index)) is None
    large = engine.ingest(trade(20_000))
    assert large is not None
    assert large.event_type in {"large_trade", "very_large_trade"}
    engine.ingest(trade(21_000))
    cluster = engine.ingest(trade(22_000))
    assert cluster is not None
    assert cluster.event_type == "aggressive_buy_cluster"


def liquidation(side="sell", value=50_000):
    return LiquidationEvent(
        market_type="futures",
        symbol="BTCUSDT",
        event_time=datetime.now(UTC),
        receive_time=datetime.now(UTC),
        source="fixture",
        side=side,
        price=100,
        quantity=value / 100,
        quote_quantity=value,
        order_status="FILLED",
    )


def test_liquidation_windows_burst_and_imbalance():
    engine = LiquidationEngine()
    metrics = None
    for _ in range(3):
        metrics = engine.ingest(liquidation())
    one_minute = metrics["windows"]["60"]
    assert one_minute["long_liquidations"] == 150_000
    assert one_minute["burst"] is True
    assert one_minute["imbalance"] == -1
    assert set(metrics["windows"]) == {"10", "60", "300", "900"}


def test_price_oi_descriptions_and_divergence():
    result = describe_derivatives(
        {
            "price_change_pct": 2,
            "open_interest_change_pct": 3,
            "cvd": -100,
            "funding_rate": 0.002,
            "liquidations_1m": 2_000_000,
        }
    )
    assert result["classification"] == "بناء مراكز جديدة محتمل"
    assert result["divergences"]
    assert result["funding_extreme"] is True
    assert result["liquidation_led_possible"] is True
    assert result["probabilistic"] is True
