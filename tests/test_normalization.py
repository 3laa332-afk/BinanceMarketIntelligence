from app.models.market import BestBidAsk, NormalizedTrade
from app.normalization.binance import normalize_message


def test_agg_trade_maker_means_aggressive_sell():
    event = normalize_message(
        {
            "e": "aggTrade",
            "E": 1700000000000,
            "s": "BTCUSDT",
            "a": 7,
            "p": "100",
            "q": "2",
            "m": True,
        },
        "spot",
    )
    assert isinstance(event, NormalizedTrade)
    assert event.side == "sell"
    assert event.quote_quantity == 200


def test_book_ticker():
    event = normalize_message(
        {"E": 1700000000000, "s": "BTCUSDT", "b": "99", "B": "2", "a": "101", "A": "1"},
        "spot",
    )
    assert isinstance(event, BestBidAsk)
    assert event.spread == 2
    assert event.spread_bps == 200


def test_futures_agg_trade_direct_message():
    event = normalize_message(
        {
            "e": "aggTrade",
            "E": 1700000000100,
            "s": "BTCUSDT",
            "a": 123,
            "p": "63500.10",
            "q": "0.250",
            "T": 1700000000000,
            "m": False,
        },
        "futures",
    )
    assert isinstance(event, NormalizedTrade)
    assert event.market_type == "futures"
    assert event.symbol == "BTCUSDT"
    assert event.price == 63500.10
    assert event.side == "buy"


def test_futures_agg_trade_combined_envelope_and_maker_side():
    event = normalize_message(
        {
            "stream": "ethusdt@aggTrade",
            "data": {
                "e": "aggTrade",
                "E": 1700000000100,
                "s": "ETHUSDT",
                "a": 456,
                "p": "1888.50",
                "q": "2.0",
                "T": 1700000000000,
                "m": True,
            },
        },
        "futures",
    )
    assert isinstance(event, NormalizedTrade)
    assert event.symbol == "ETHUSDT"
    assert event.side == "sell"
    assert event.quote_quantity == 3777
