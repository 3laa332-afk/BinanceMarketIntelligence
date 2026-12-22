from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.orderbooks.book import (
    LocalOrderBook,
    OrderBookDelta,
    SequenceGap,
    StartupAlignment,
)
from app.orderbooks.manager import OrderBookManager


def delta(first, final, bids=(), asks=(), market="spot", previous=None):
    return OrderBookDelta(
        market_type=market,
        symbol="BTCUSDT",
        first_update_id=first,
        final_update_id=final,
        previous_update_id=previous,
        bids=list(bids),
        asks=list(asks),
        event_time=datetime.now(UTC),
        receive_time=datetime.now(UTC),
    )


def synchronized_book(market="spot"):
    book = LocalOrderBook(market, "BTCUSDT")
    if market == "spot":
        book.buffer_delta(delta(101, 101))
    else:
        book.buffer_delta(delta(100, 101, market="futures", previous=99))
    book.load_snapshot(
        100,
        [["99.0", "10"], ["98.0", "20"]],
        [["101.0", "10"], ["102.0", "20"]],
    )
    if market == "spot":
        book.apply(delta(102, 102))
        book.apply(delta(103, 103))
    else:
        book.apply(delta(102, 102, market="futures", previous=101))
        book.apply(delta(103, 103, market="futures", previous=102))
    return book


def test_snapshot_and_buffered_spot_updates():
    book = LocalOrderBook("spot", "BTCUSDT")
    book.buffer_delta(delta(101, 102, [("99.0", "12")], [("101.0", "0")]))
    book.load_snapshot(100, [["99.0", "10"]], [["101.0", "10"], ["102.0", "5"]])
    assert book.status == "validating"
    assert book.last_update_id == 102
    assert book.bids[Decimal("99.0")] == 12
    assert Decimal("101.0") not in book.asks


def test_spot_gap_detection():
    book = synchronized_book()
    with pytest.raises(SequenceGap):
        book.apply(delta(105, 106))
    assert book.gap_count == 1
    assert book.status == "resyncing"


def test_futures_previous_update_id_chain():
    book = synchronized_book("futures")
    assert book.apply(delta(104, 104, market="futures", previous=103))
    with pytest.raises(SequenceGap):
        book.apply(delta(105, 105, market="futures", previous=99))


def test_reason_counters_are_complete_and_polling_does_not_increment_them():
    manager = OrderBookManager(rest=None)
    manager.reconcile({("spot", "BTCUSDT")})
    first = manager.diagnostics()["reason_counters"]
    second = manager.diagnostics()["reason_counters"]
    assert first == second
    assert first["ranking_refresh_unchanged"] == 0
    assert first["websocket_reconnect"] == 0
    assert first["snapshot_http_429"] == 0


def test_futures_snapshot_bridge_uses_snapshot_update_id():
    book = LocalOrderBook("futures", "BTCUSDT")
    book.buffer_delta(delta(100, 101, market="futures", previous=99))
    book.load_snapshot(100, [["99", "10"]], [["101", "10"]])
    assert book.status == "validating"
    assert book.last_update_id == 101


def test_decimal_keys_zero_deletion_and_trim():
    book = synchronized_book()
    book.apply(delta(104, 104, [("99.00000000", "0"), ("99.12345678", "2")]))
    assert Decimal("99.0") not in book.bids
    assert Decimal("99.12345678") in book.bids


def test_depth_metrics_imbalance_microprice_and_slippage():
    book = synchronized_book()
    metrics = book.metrics(test_sizes=(1000, 50_000))
    assert metrics is not None
    assert metrics.mid_price == 100
    assert metrics.spread_bps == pytest.approx(200)
    assert metrics.microprice == 100
    assert "0.10%" in metrics.depth_imbalance
    assert isinstance(metrics.book_slope, float)
    assert isinstance(metrics.slippage["1000"]["buy"], float)
    assert metrics.slippage["50000"]["buy"] == "insufficient_depth"


class FakeRest:
    async def depth(self, symbol, market_type, limit):
        return {
            "lastUpdateId": 100,
            "bids": [["99", "10"]],
            "asks": [["101", "10"]],
        }


@pytest.mark.asyncio
async def test_manager_automatic_snapshot_sync():
    manager = OrderBookManager(FakeRest())
    payload = {
        "e": "depthUpdate",
        "E": int(datetime.now(UTC).timestamp() * 1000),
        "s": "BTCUSDT",
        "U": 101,
        "u": 101,
        "b": [["99", "11"]],
        "a": [],
    }
    await manager.on_message(payload, "spot")
    await manager.sync_tasks[("spot", "BTCUSDT")]
    book = manager.get("spot", "BTCUSDT")
    assert book is not None
    assert book.status == "validating"
    assert book.last_update_id == 101


def test_old_events_are_discarded_before_spot_snapshot_alignment():
    book = LocalOrderBook("spot", "BTCUSDT")
    book.buffer_delta(delta(90, 100))
    book.buffer_delta(delta(101, 101))
    book.load_snapshot(100, [["99", "1"]], [["101", "1"]])
    assert book.last_update_id == 101
    assert book.startup_alignments == 0


def test_first_spot_event_may_cover_snapshot_successor():
    book = LocalOrderBook("spot", "BTCUSDT")
    book.buffer_delta(delta(99, 103))
    book.load_snapshot(100, [["99", "1"]], [["101", "1"]])
    assert book.last_update_id == 103
    assert book.status == "validating"


def test_startup_alignment_is_not_a_true_gap():
    book = LocalOrderBook("spot", "BTCUSDT")
    book.buffer_delta(delta(105, 106))
    with pytest.raises(StartupAlignment):
        book.load_snapshot(100, [["99", "1"]], [["101", "1"]])
    assert book.startup_alignments == 1
    assert book.gap_count == 0


class BlockingRest:
    def __init__(self):
        import asyncio

        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def depth(self, symbol, market_type, limit):
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return {
            "lastUpdateId": 100,
            "bids": [["99", "10"]],
            "asks": [["101", "10"]],
        }


@pytest.mark.asyncio
async def test_events_arriving_during_snapshot_are_buffered():
    rest = BlockingRest()
    manager = OrderBookManager(rest)
    first = {
        "e": "depthUpdate",
        "E": 1,
        "s": "BTCUSDT",
        "U": 101,
        "u": 101,
        "b": [],
        "a": [],
    }
    await manager.on_message(first, "spot")
    await rest.started.wait()
    second = dict(first, U=102, u=102)
    await manager.on_message(second, "spot")
    assert len(manager.get("spot", "BTCUSDT").buffer) == 2
    rest.release.set()
    await manager.sync_tasks[("spot", "BTCUSDT")]
    assert manager.get("spot", "BTCUSDT").last_update_id == 102


@pytest.mark.asyncio
async def test_old_websocket_generation_is_ignored():
    manager = OrderBookManager(FakeRest())
    payload = {
        "e": "depthUpdate",
        "E": 1,
        "s": "BTCUSDT",
        "U": 101,
        "u": 101,
        "b": [],
        "a": [],
        "_bmi_generation": 2,
        "_bmi_channel": "spot_deep_0",
    }
    await manager.on_message(payload, "spot")
    old = dict(payload, U=102, u=102, _bmi_generation=1)
    await manager.on_message(old, "spot")
    assert manager.ignored_old_generation == 1


@pytest.mark.asyncio
async def test_duplicate_resync_requests_share_one_task():
    rest = BlockingRest()
    manager = OrderBookManager(rest)
    payload = {
        "e": "depthUpdate",
        "E": 1,
        "s": "BTCUSDT",
        "U": 101,
        "u": 101,
        "b": [],
        "a": [],
    }
    await manager.on_message(payload, "spot")
    await rest.started.wait()
    manager._ensure_sync(("spot", "BTCUSDT"))
    assert rest.calls == 1
    rest.release.set()
    await manager.sync_tasks[("spot", "BTCUSDT")]


@pytest.mark.asyncio
async def test_ranking_refresh_preserves_book_during_sync():
    rest = BlockingRest()
    manager = OrderBookManager(rest)
    required = {("spot", "BTCUSDT")}
    manager.reconcile(required)
    book = manager.get("spot", "BTCUSDT")
    payload = {
        "e": "depthUpdate",
        "E": 1,
        "s": "BTCUSDT",
        "U": 101,
        "u": 101,
        "b": [],
        "a": [],
    }
    await manager.on_message(payload, "spot")
    await rest.started.wait()
    manager.reconcile(required)
    assert manager.get("spot", "BTCUSDT") is book
    assert rest.calls == 1
    rest.release.set()
    await manager.sync_tasks[("spot", "BTCUSDT")]


def test_reconcile_releases_demoted_books():
    manager = OrderBookManager(FakeRest())
    manager.reconcile({("spot", "BTCUSDT"), ("futures", "ETHUSDT")})
    assert len(manager.books) == 2
    manager.reconcile({("spot", "BTCUSDT")})
    assert set(manager.books) == {("spot", "BTCUSDT")}
