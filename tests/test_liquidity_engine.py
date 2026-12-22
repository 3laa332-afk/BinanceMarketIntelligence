from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.engines.liquidity_engine import LiquidityEngine
from app.orderbooks.book import LocalOrderBook, OrderBookDelta


def update(book, uid, bids=(), asks=()):
    book.apply(
        OrderBookDelta(
            "spot",
            "BTCUSDT",
            uid,
            uid,
            None,
            list(bids),
            list(asks),
            datetime.now(UTC),
            datetime.now(UTC),
        )
    )


def make_book():
    book = LocalOrderBook("spot", "BTCUSDT")
    bids = [[str(100 - index / 100), "1"] for index in range(1, 20)]
    asks = [[str(100 + index / 100), "1"] for index in range(1, 20)]
    bids[5][1] = "20"
    book.buffer_delta(
        OrderBookDelta(
            "spot",
            "BTCUSDT",
            101,
            101,
            None,
            [],
            [],
            datetime.now(UTC),
            datetime.now(UTC),
        )
    )
    book.load_snapshot(100, bids, asks)
    update(book, 102)
    update(book, 103)
    return book


def test_wall_appearance_strengthen_weaken_and_withdraw():
    book, engine = make_book(), LiquidityEngine()
    wall = engine.analyze(book)["walls"][0]
    assert wall["status"] == "appeared"
    price = str(wall["price"])
    update(book, 104, [(price, "30")])
    assert engine.analyze(book)["walls"][0]["status"] == "strengthened"
    update(book, 105, [(price, "15")])
    assert engine.analyze(book)["walls"][0]["status"] == "weakened"
    update(book, 106, [(price, "0")])
    engine.analyze(book)
    final = engine.walls_for("spot", "BTCUSDT")[0]
    assert final["status"] == "withdrawn"
    assert final["invalidation_reason"]


def test_level_below_wall_threshold_is_weakened_not_withdrawn():
    book, engine = make_book(), LiquidityEngine()
    wall = engine.analyze(book)["walls"][0]
    update(book, 104, [(str(wall["price"]), "3")])
    engine.analyze(book)
    tracked = engine.walls[wall["wall_id"]]
    assert tracked.status == "weakened"
    assert tracked.invalidation_reason == "level_remains_below_wall_threshold"
    for uid in range(105, 109):
        update(book, uid)
        engine.analyze(book)
    assert tracked.status == "expired"
    assert tracked.invalidation_reason == "below_wall_threshold_for_five_samples"


def test_liquidity_vacuum_and_shift_windows():
    book = make_book()
    book.asks = {Decimal(str(100 + index / 100)): Decimal(1) for index in range(1, 13)}
    book.asks[Decimal("100.50")] = Decimal("0.01")
    book.asks[Decimal("100.51")] = Decimal(1)
    engine = LiquidityEngine()
    first = engine.analyze(book)
    assert first["vacuum"]
    assert first["vacuum"][0]["direction"] == "above"
    assert "10" in first["shift"]["windows"]
    best_bid = str(max(book.bids))
    update(book, 104, [(best_bid, "5")])
    second = engine.analyze(book)
    assert second["shift"]["windows"]["10"]["net_bid_liquidity_change"] > 0


def test_varied_vacuums_use_robust_score_without_saturating_at_100():
    book = make_book()
    book.asks = {
        **{Decimal(str(100 + index / 100)): Decimal(1) for index in range(1, 13)},
        Decimal("100.35"): Decimal("0.01"),
        Decimal("100.36"): Decimal(1),
        Decimal("100.90"): Decimal("0.03"),
        Decimal("100.91"): Decimal(1),
    }
    vacuums = LiquidityEngine().analyze(book)["vacuum"]
    scores = [row["vacuum_score"] for row in vacuums]
    assert len(scores) >= 2
    assert len({round(score, 4) for score in scores}) > 1
    assert all(score < 100 for score in scores)


def test_bid_and_ask_walls_and_normal_level_rejection():
    book = make_book()
    book.asks[Decimal("100.06")] = Decimal(25)
    result = LiquidityEngine().analyze(book)
    assert {wall["side"] for wall in result["walls"]} == {"bid", "ask"}
    assert all(wall["relative_size"] >= 3 for wall in result["walls"])
    assert not any(wall["price"] == 100.01 for wall in result["walls"])


def test_wall_fields_robust_zscore_and_stable_identity():
    book, engine = make_book(), LiquidityEngine()
    first = engine.analyze(book)["walls"][0]
    second = engine.analyze(book)["walls"][0]
    assert first["wall_id"] == second["wall_id"]
    assert first["robust_zscore"] >= 3
    assert first["evidence"]


def test_moved_wall_keeps_identity_within_two_ticks():
    book, engine = make_book(), LiquidityEngine()
    first = engine.analyze(book)["walls"][0]
    old = Decimal(str(first["price"]))
    quantity = book.bids.pop(old)
    book.bids[old - Decimal("0.01")] = quantity
    moved = engine.analyze(book)["walls"][0]
    assert moved["wall_id"] == first["wall_id"]
    assert moved["status"] == "moved"


def test_resync_invalidates_without_withdrawal():
    book, engine = make_book(), LiquidityEngine()
    wall = engine.analyze(book)["walls"][0]
    engine.invalidate("spot", "BTCUSDT", "resync")
    row = next(
        item for item in engine.walls_for("spot", "BTCUSDT") if item["wall_id"] == wall["wall_id"]
    )
    assert row["status"] == "invalidated"
    assert row["invalidation_reason"] == "invalidated_by_resync"


def test_trade_touch_causes_partial_fill_then_consumed_when_crossed():
    book, engine = make_book(), LiquidityEngine()
    wall = engine.analyze(book)["walls"][0]
    price = wall["price"]
    engine.observe_trade("spot", "BTCUSDT", price, 1, datetime.now(UTC))
    update(book, 104, [(str(price), "15")])
    partial = engine.analyze(book)["walls"][0]
    assert partial["status"] == "partially_filled"
    engine.observe_trade("spot", "BTCUSDT", price, 1, datetime.now(UTC))
    book.bids = {Decimal(str(99.80 - index / 100)): Decimal(1) for index in range(12)}
    book.asks = {Decimal(str(99.90 + index / 100)): Decimal(1) for index in range(12)}
    engine.analyze(book)
    tracked = engine.walls[wall["wall_id"]]
    assert tracked.status == "consumed"


def test_two_distinct_walls_are_not_merged():
    book = make_book()
    book.bids[Decimal("99.80")] = Decimal(25)
    engine = LiquidityEngine()
    walls = [row for row in engine.analyze(book)["walls"] if row["side"] == "bid"]
    assert len({row["wall_id"] for row in walls}) == 2


def test_expired_wall_and_bounded_ring_buffer():
    book, engine = make_book(), LiquidityEngine(history_size=3)
    wall = engine.analyze(book)["walls"][0]
    tracked = engine.walls[wall["wall_id"]]
    tracked.last_seen = datetime.now(UTC) - timedelta(seconds=400)
    engine._expire(("spot", "BTCUSDT"), datetime.now(UTC))
    assert tracked.status == "expired"
    for uid in range(104, 110):
        update(book, uid)
        engine.analyze(book)
    assert len(engine.history[("spot", "BTCUSDT")]) == 3


def test_terminal_walls_are_purged_after_retention_window():
    book, engine = make_book(), LiquidityEngine()
    wall = engine.analyze(book)["walls"][0]
    tracked = engine.walls[wall["wall_id"]]
    tracked.last_seen = datetime.now(UTC) - timedelta(seconds=700)
    engine._expire(("spot", "BTCUSDT"), datetime.now(UTC))
    tracked.terminal_at = datetime.now(UTC) - timedelta(seconds=650)
    engine._last_purge = datetime.now(UTC) - timedelta(seconds=20)

    engine._purge_terminal(datetime.now(UTC))

    assert wall["wall_id"] not in engine.walls


def test_vacuum_rejected_for_insufficient_samples():
    book = make_book()
    book.asks = {Decimal("100.01"): Decimal(1)}
    assert LiquidityEngine().analyze(book)["vacuum"] == []


def test_detailed_slippage_and_insufficient_depth():
    result = LiquidityEngine().analyze(make_book())["slippage"]
    assert result["1000"]["buy"]["average_execution_price"] is not None
    assert result["1000"]["buy"]["levels_consumed"] > 0
    assert result["50000"]["buy"]["insufficient_depth"] is True


def test_liquidity_analysis_reuses_precomputed_orderbook_metrics(monkeypatch):
    book = make_book()
    metrics = book.metrics()
    assert metrics is not None

    def unexpected_recalculation():
        pytest.fail("precomputed orderbook metrics should be reused")

    monkeypatch.setattr(book, "metrics", unexpected_recalculation)
    result = LiquidityEngine().analyze(book, metrics=metrics)

    assert result["data_freshness"] == "live"


def test_stale_book_rejection_marks_previous_result_stale():
    book, engine = make_book(), LiquidityEngine()
    engine.analyze(book)
    book.status = "resyncing"
    result = engine.analyze(book)
    assert result["data_freshness"] == "stale"
    assert result["stale_reason"] == "book_resyncing"
    assert all(wall["status"] == "invalidated" for wall in result["walls"])
