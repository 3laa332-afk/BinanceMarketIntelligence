from datetime import UTC, datetime, timedelta

import pytest

from app.engines.derivatives_engine import classify_price_oi
from app.engines.orderbook_engine import LocalOrderBook, SequenceGap
from app.engines.trade_flow_engine import TradeFlowEngine
from app.models.market import NormalizedTrade, OrderBookUpdate


def trade(side: str, qty: float) -> NormalizedTrade:
    return NormalizedTrade(
        market_type="spot",
        symbol="BTCUSDT",
        event_time=datetime.now(UTC),
        source="fixture",
        trade_id=int(qty * 10),
        price=100,
        quantity=qty,
        quote_quantity=qty * 100,
        side=side,
    )


def test_delta_cvd_and_rate():
    engine = TradeFlowEngine()
    first = trade("buy", 2).model_copy(
        update={"receive_time": datetime.now(UTC) - timedelta(seconds=10)}
    )
    engine.ingest(first)
    result = engine.ingest(trade("sell", 1))[1]
    assert result.buy_volume == 200
    assert result.sell_volume == 100
    assert result.delta == 100
    assert result.cvd == 100
    assert result.rate_ready
    assert result.rate_sample_seconds == pytest.approx(10, rel=0.1)
    assert result.trades_per_second == pytest.approx(0.2, rel=0.1)


def test_trade_rate_is_not_reported_with_insufficient_sample():
    result = TradeFlowEngine().ingest(trade("buy", 1))[1]
    assert not result.rate_ready
    assert result.trades_per_second is None


def test_orderbook_snapshot_update_and_gap():
    book = LocalOrderBook()
    book.snapshot(10, [["99", "2"]], [["101", "1"]])
    update = OrderBookUpdate(
        market_type="spot",
        symbol="BTCUSDT",
        event_time=datetime.now(UTC),
        source="fixture",
        first_update_id=11,
        final_update_id=11,
        bids=[(100, 3)],
        asks=[(101, 0)],
    )
    book.update(update)
    assert book.bids[100] == 3
    assert 101 not in book.asks
    with pytest.raises(SequenceGap):
        book.update(update.model_copy(update={"first_update_id": 20, "final_update_id": 20}))
    assert book.requires_resync


@pytest.mark.parametrize(
    ("price", "oi", "expected"),
    [
        (1, 1, "probable_new_long_positioning"),
        (1, -1, "probable_short_covering"),
        (-1, 1, "probable_new_short_positioning"),
        (-1, -1, "probable_long_unwinding"),
    ],
)
def test_price_oi_classification(price, oi, expected):
    assert classify_price_oi(price, oi) == expected
