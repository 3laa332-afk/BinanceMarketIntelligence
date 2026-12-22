import asyncio
import time
from datetime import UTC, datetime

import pytest

from app.collectors.futures_collector import (
    futures_market_streams,
    futures_public_streams,
    futures_streams,
)
from app.collectors.websocket_manager import WebSocketManager
from app.engines.trade_flow_engine import TradeFlowEngine
from app.normalization.binance import normalize_message


async def noop_handler(payload, market):
    return None


def test_futures_subscription_names_are_lowercase():
    streams = futures_streams(["BTCUSDT", "EthUsdt"])
    assert "btcusdt@aggTrade" in streams
    assert "ethusdt@aggTrade" in streams
    assert all(stream.split("@", 1)[0].islower() for stream in streams)
    assert all("@bookTicker" not in stream for stream in futures_market_streams(["BTCUSDT"]))
    assert futures_public_streams(["BTCUSDT"]) == ["btcusdt@bookTicker"]


def test_combined_and_direct_message_identity():
    combined = {
        "stream": "btcusdt@aggTrade",
        "data": {"e": "aggTrade", "s": "BTCUSDT", "E": 1700000000000},
    }
    direct = {"e": "aggTrade", "s": "ETHUSDT", "E": 1700000000000}
    assert WebSocketManager._message_identity(combined)[:2] == ("aggTrade", "BTCUSDT")
    assert WebSocketManager._message_identity(direct)[:2] == ("aggTrade", "ETHUSDT")
    assert isinstance(WebSocketManager._message_identity(direct)[2], datetime)


def test_physical_reconnect_advances_generation_without_membership_change():
    manager = WebSocketManager(noop_handler)
    streams = ["btcusdt@depth@100ms", "ethusdt@depth@100ms"]
    manager.channel_generations["futures_public_depth_0"] = 4
    manager.stream_generations[("futures", streams[0])] = 7
    generation, stream_generations = manager._advance_reconnect_generation(
        "futures", "futures_public_depth_0", streams
    )
    assert generation == 5
    assert stream_generations == {
        "btcusdt@depth@100ms": 8,
        "ethusdt@depth@100ms": 1,
    }
    assert streams == ["btcusdt@depth@100ms", "ethusdt@depth@100ms"]


def test_diagnostics_are_safe_metadata_only():
    manager = WebSocketManager(noop_handler)
    manager.subscriptions["futures"] = ["btcusdt@aggTrade"]
    counter = manager.stream_counters[("futures", "BTCUSDT", "aggTrade")]
    counter["received"] = 3
    counter["last_receive_time"] = datetime.now(UTC)
    result = manager.diagnostics()
    assert result["subscriptions"]["futures"] == ["btcusdt@aggTrade"]
    assert result["streams"][0]["received"] == 3
    assert "payload" not in result["streams"][0]


@pytest.mark.asyncio
async def test_agg_trade_microbatch_preserves_counts_under_burst():
    manager = WebSocketManager(noop_handler, queue_size=100)
    counter = manager.stream_counters[("futures", "BTCUSDT", "aggTrade")]
    payload = {
        "e": "aggTrade",
        "E": 1700000000000,
        "T": 1700000000000,
        "s": "BTCUSDT",
        "a": 1,
        "p": "100",
        "q": "2",
        "m": False,
    }
    now = datetime.now(UTC)
    payload["_bmi_receive_time"] = now
    for _ in range(10_000):
        manager._accumulate_trade(payload, "futures", counter)
    batch = manager._trade_batches[("futures", "BTCUSDT")]
    assert batch["buy_count"] == 10_000
    assert batch["buy_quote"] == 2_000_000
    batch["started"] = time.monotonic() - 1
    task = asyncio.create_task(manager.flush_trade_batches(interval=0.01))
    await asyncio.sleep(0.02)
    manager.stop_event.set()
    await task
    queued, market = manager.trade_queue.get_nowait()
    assert market == "futures"
    assert queued["_bmi_trade_count"] == 10_000
    assert float(queued["p"]) * float(queued["q"]) == pytest.approx(2_000_000)
    assert queued["_bmi_max_quote"] == 200
    assert counter["enqueued"] == 10_000
    assert counter["queue_dropped"] == 0


@pytest.mark.asyncio
async def test_trade_backpressure_waits_instead_of_dropping():
    manager = WebSocketManager(noop_handler, queue_size=100)
    counter = manager.stream_counters[("spot", "BTCUSDT", "aggTrade")]
    payload = {
        "e": "aggTrade",
        "s": "BTCUSDT",
        "_bmi_trade_count": 5,
        "_bmi_receive_time": datetime.now(UTC),
    }
    for _ in range(manager.trade_queue.maxsize):
        manager.trade_queue.put_nowait((payload, "spot"))
    pending = asyncio.create_task(
        manager._put_lossless(manager.trade_queue, payload, "spot", counter, weight=5)
    )
    await asyncio.sleep(0)
    assert not pending.done()
    manager.trade_queue.get_nowait()
    manager.trade_queue.task_done()
    await pending
    assert counter["backpressure_count"] == 1
    assert counter["queue_dropped"] == 0


def test_latest_streams_replace_pending_value_without_stale_delivery():
    manager = WebSocketManager(noop_handler)
    counter = manager.stream_counters[("futures", "BTCUSDT", "markPriceUpdate")]
    first = {"e": "markPriceUpdate", "s": "BTCUSDT", "p": "100"}
    latest = {"e": "markPriceUpdate", "s": "BTCUSDT", "p": "101"}
    key = ("futures", "BTCUSDT", "markPriceUpdate")
    manager._store_latest(first, "futures", key, counter)
    manager._store_latest(latest, "futures", key, counter)
    assert manager._latest[key][0]["p"] == "101"
    assert counter["coalesced"] == 1


@pytest.mark.asyncio
async def test_mixed_trade_batch_preserves_count_delta_cvd_and_largest_trade():
    manager = WebSocketManager(noop_handler)
    counter = manager.stream_counters[("spot", "BTCUSDT", "aggTrade")]
    now = datetime.now(UTC)
    timestamp = int(now.timestamp() * 1000)
    trades = [
        {"p": "100", "q": "2", "m": False},
        {"p": "101", "q": "3", "m": False},
        {"p": "99", "q": "4", "m": True},
    ]
    for index, values in enumerate(trades):
        manager._accumulate_trade(
            {
                "e": "aggTrade",
                "s": "BTCUSDT",
                "a": index,
                "E": timestamp,
                "T": timestamp,
                "_bmi_receive_time": now,
                **values,
            },
            "spot",
            counter,
        )
    manager._trade_batches[("spot", "BTCUSDT")]["started"] = time.monotonic() - 1
    task = asyncio.create_task(manager.flush_trade_batches(interval=0.01))
    await asyncio.sleep(0.02)
    manager.stop_event.set()
    await task
    engine = TradeFlowEngine()
    while not manager.trade_queue.empty():
        payload, market = manager.trade_queue.get_nowait()
        trade = normalize_message(payload, market)
        engine.ingest_realtime(trade, interval=0)
    metrics = engine.calculate(("spot", "BTCUSDT"), 60)
    assert metrics.trade_count == 3
    assert metrics.buy_volume == pytest.approx(503)
    assert metrics.sell_volume == pytest.approx(396)
    assert metrics.delta == pytest.approx(107)
    assert metrics.cvd == pytest.approx(107)
    assert metrics.largest_trade == pytest.approx(396)
