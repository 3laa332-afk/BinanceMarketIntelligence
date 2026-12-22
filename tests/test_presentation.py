import asyncio
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.runtime import MarketRuntime
from dashboard.presentation import (
    FIELD_LABELS,
    classify_activity,
    classify_price,
    classify_queue,
    classify_spread,
    format_compact,
    present_row,
    translate_value,
)


def test_field_and_state_translation():
    assert FIELD_LABELS["monitoring_score"] == "درجة النشاط"
    assert translate_value("futures") == "عقود"
    assert translate_value("advanced") == "تحليل متقدم"
    assert translate_value("unknown") == "غير مصنفة (unknown)"


@pytest.mark.parametrize(
    ("value", "label"),
    [(4, "ارتفاع قوي"), (1, "ارتفاع محدود"), (-1, "انخفاض محدود"), (-4, "انخفاض قوي")],
)
def test_price_classification(value, label):
    assert classify_price(value)[0] == label


@pytest.mark.parametrize(
    ("value", "label"),
    [(85, "نشاط مرتفع جدًا"), (70, "نشاط مرتفع"), (50, "نشاط متوسط"), (30, "نشاط ضعيف")],
)
def test_activity_classification(value, label):
    assert classify_activity(value)[0] == label


@pytest.mark.parametrize(
    ("value", "label"),
    [(1, "ممتازة"), (3, "جيدة"), (7, "متوسطة"), (12, "ضعيفة أو انزلاق مرتفع")],
)
def test_spread_classification(value, label):
    assert classify_spread(value)[0] == label


@pytest.mark.parametrize(
    ("size", "label"),
    [(10, "طبيعي"), (40, "ضغط متوسط"), (70, "ضغط مرتفع"), (90, "خطر فقد بيانات")],
)
def test_queue_classification(size, label):
    assert classify_queue(size, 100)["label"] == label


def base_row(**updates):
    row = {
        "symbol": "BTCUSDT",
        "market_type": "spot",
        "price": 100,
        "price_change_pct": 1,
        "monitoring_score": 50,
        "quote_volume": 20_000_000,
        "spread_bps": 1,
        "last_update": datetime.now(UTC),
        "trade_rate_ready": True,
        "delta": 10,
    }
    row.update(updates)
    return row


def test_strong_rise_and_fall_explanations_are_cautious():
    rise = present_row(base_row(symbol="COTIUSDT", price_change_pct=49.8), True)
    fall = present_row(base_row(symbol="BANKUSDT", price_change_pct=-26.1), True)
    assert "مخاطرة مطاردة السعر" in rise["التفسير"]
    assert "لا يعني أنها فرصة شراء" in fall["التفسير"]
    forbidden = ("شراء الآن", "ربح مضمون", "فرصة مؤكدة", "حيتان مؤكدة")
    assert not any(word in rise["التفسير"] + fall["التفسير"] for word in forbidden)


def test_disconnected_websocket_and_missing_values_have_safe_text():
    view = present_row(
        base_row(
            price=None,
            price_change_pct=None,
            monitoring_score=None,
            spread_bps=None,
            delta=None,
            trade_rate_ready=False,
        ),
        False,
    )
    assert "التحليل اللحظي غير مكتمل" in view["التفسير"]
    rendered = " ".join(str(value) for key, value in view.items() if key != "_raw")
    assert "None" not in rendered
    assert "null" not in rendered
    assert "غير متاح" in rendered


def test_presentation_does_not_mutate_raw_values():
    row = base_row()
    before = deepcopy(row)
    view = present_row(row, True)
    assert row == before
    assert view["_raw"] == before


def test_large_number_formatting():
    assert format_compact(1_500) == "1.50 ألف"
    assert format_compact(2_500_000) == "2.50 مليون"
    assert format_compact(3_500_000_000) == "3.50 مليار"


@pytest.mark.asyncio
async def test_runtime_health_states():
    runtime = MarketRuntime(Settings())
    try:
        runtime.running = True
        runtime.started_at = datetime.now(UTC)
        health = runtime.health()
        assert health["status"] == "starting"
        assert health["initialization_state"] == "not_started"
        assert "last_rest_error" in health
        assert "last_rest_attempt" in health
        assert "next_retry_at" in health
        assert "health_component_ms" in health
        assert "event_loop_lag_ms" in health

        runtime.started_at = datetime(2020, 1, 1, tzinfo=UTC)
        assert runtime.health()["status"] == "unavailable"

        runtime.latest[("spot", "BTCUSDT")] = {"last_update": datetime.now(UTC)}
        runtime.rest.ok = True
        assert runtime.health()["status"] == "degraded"

        runtime.ws.connections["spot_deep_0"] = True
        runtime.ws.last_message = datetime.now(UTC)
        assert runtime.health()["status"] == "healthy"
    finally:
        await runtime.rest.close()


@pytest.mark.asyncio
async def test_event_loop_lag_monitor_records_scheduling_delay():
    runtime = MarketRuntime(Settings())
    monitor = asyncio.create_task(runtime._monitor_event_loop_lag(0.01))
    try:
        await asyncio.sleep(0.035)
        assert runtime.event_loop_lag_ms >= 0
        assert runtime.event_loop_lag_max_ms >= runtime.event_loop_lag_ms
    finally:
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)
        await runtime.rest.close()


@pytest.mark.asyncio
async def test_light_market_refresh_yields_during_large_symbol_batches():
    runtime = object.__new__(MarketRuntime)
    runtime.settings = SimpleNamespace(enable_spot=True, enable_futures=False)
    symbols = [f"COIN{index}USDT" for index in range(250)]
    rows = [
        {
            "symbol": symbol,
            "lastPrice": "10",
            "priceChangePercent": "1",
            "volume": "100",
            "quoteVolume": "1000000",
            "count": 100,
        }
        for symbol in symbols
    ]

    class FakeRest:
        async def ticker_24h(self, market):
            return rows

        async def book_tickers(self, market):
            return [
                {"symbol": symbol, "bidPrice": "9.9", "askPrice": "10.1"}
                for symbol in symbols
            ]

    class FakeUniverse:
        def active(self, market):
            return [SimpleNamespace(symbol=symbol) for symbol in symbols]

    observed_during_refresh = []

    class FakeSpotFutures:
        calls = 0

        def ingest(self, *_args):
            self.calls += 1
            if self.calls == 100:
                async def observe_refresh_progress():
                    await asyncio.sleep(0)
                    observed_during_refresh.append(runtime.light_updates)

                asyncio.create_task(observe_refresh_progress())

    from app.universe.selector import DynamicSymbolSelector

    runtime.rest = FakeRest()
    runtime.universe = FakeUniverse()
    runtime.latest = {}
    runtime.spot_futures = FakeSpotFutures()
    runtime.selector = DynamicSymbolSelector([], min_volume=0, residence_seconds=0)
    runtime.rankings = {"spot": [], "futures": []}
    runtime.light_updates = 0
    runtime._queue_cross_market = lambda _symbol: None

    await runtime.refresh_light_market()

    assert runtime.spot_futures.calls == 500
    assert observed_during_refresh == [0]
    assert runtime.light_updates == 1


@pytest.mark.asyncio
async def test_runtime_start_returns_while_binance_universe_discovery_is_pending():
    runtime = MarketRuntime(Settings(enable_futures=False))
    discovery_started = asyncio.Event()

    async def noop_initialize():
        return None

    async def slow_universe_refresh(_markets):
        discovery_started.set()
        await asyncio.Event().wait()

    runtime.database.initialize = noop_initialize
    runtime.telemetry_database.initialize = noop_initialize
    runtime.operations.initialize = noop_initialize
    runtime.universe.refresh = slow_universe_refresh

    try:
        await asyncio.wait_for(runtime.start(), timeout=1)
        await asyncio.wait_for(discovery_started.wait(), timeout=1)
        assert runtime.running is True
        assert runtime.initialization_state == "retrying"
    finally:
        runtime.running = False
        for task in runtime.tasks:
            task.cancel()
        if runtime._event_loop_lag_task:
            runtime._event_loop_lag_task.cancel()
        await asyncio.gather(*runtime.tasks, runtime._event_loop_lag_task, return_exceptions=True)
        await runtime.rest.close()
        await runtime.database.close()
        await runtime.telemetry_database.close()


@pytest.mark.asyncio
async def test_depth_messages_skip_expensive_liquidity_metrics_within_analysis_interval():
    runtime = object.__new__(MarketRuntime)
    metrics_calls = 0

    class FakeBook:
        def __init__(self):
            self.market_type = "spot"
            self.symbol = "BTCUSDT"
            self.max_levels = 1000
            self.bids = {}
            self.asks = {}
            self.status = "synchronized"
            self.last_update_id = 10
            self.last_update_at = datetime.now(UTC)
            self.connection_generation = 1

        def metrics(self):
            nonlocal metrics_calls
            metrics_calls += 1
            return SimpleNamespace(mid_price=100.0)

    book = FakeBook()

    async def on_message(_payload, _market):
        return None

    ingested = []
    runtime.orderbooks = SimpleNamespace(on_message=on_message, get=lambda *_: book)
    runtime._last_orderbook_analysis = {}
    runtime.spot_futures = SimpleNamespace(ingest=lambda *args: ingested.append(args))
    runtime._queue_cross_market = lambda _symbol: None
    runtime._liquidity_latest = {}
    runtime._liquidity_pending = set()
    runtime.liquidity_queue = asyncio.Queue()
    payload = {"data": {"e": "depthUpdate", "s": "BTCUSDT", "E": 1}}

    await runtime.handle_message(payload, "spot")
    await runtime.handle_message(payload, "spot")

    assert metrics_calls == 1
    assert len(ingested) == 1
    assert runtime.liquidity_queue.qsize() == 1
