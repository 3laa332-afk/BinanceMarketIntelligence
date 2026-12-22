import asyncio
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import PublishAnalyticsInput, router
from app.engines.large_trade_engine import LargeTradeEngine
from app.engines.liquidation_engine import LiquidationEngine
from app.engines.liquidity_engine import LiquidityEngine
from app.engines.spot_futures_engine import SpotFuturesEngine
from app.orderbooks.book import LocalOrderBook


class FakeRuntime:
    def __init__(self):
        self.running = True
        self.latest = {("spot", "BTCUSDT"): {"price": 100}}
        self.database = type(
            "AlertDatabase",
            (),
            {"alert_history": lambda self, limit: asyncio.sleep(0, result=[])},
        )()
        self.telemetry_database = type(
            "AlertDatabase",
            (),
            {"alert_history": lambda self, limit: asyncio.sleep(0, result=[])},
        )()
        self.settings = type(
            "Settings", (), {"market_mode": "watchlist", "watchlist": ["BTCUSDT"]}
        )()
        self.ws = type("WebSocket", (), {"diagnostics": lambda self: {"streams": []}})()

    def health(self):
        return {"status": "healthy"}

    def is_fresh(self, timestamp):
        return True


def make_client():
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = FakeRuntime()
    return TestClient(app)


def test_health_and_market_validation():
    client = make_client()
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/market/BTCUSDT").status_code == 200
    assert client.get("/market/BTC-USDT").status_code == 422
    assert client.get("/diagnostics/streams").json() == {"streams": []}


def test_alert_history_merges_primary_and_telemetry_databases():
    client = make_client()
    runtime = client.app.state.runtime
    older = datetime(2026, 12, 3, 10, tzinfo=UTC)
    newer = datetime(2026, 12, 3, 11, tzinfo=UTC)
    runtime.database.alert_history = lambda limit: asyncio.sleep(
        0, result=[(older, {"symbol": "BTCUSDT"})]
    )
    runtime.telemetry_database.alert_history = lambda limit: asyncio.sleep(
        0, result=[(newer, {"symbol": "ETHUSDT"})]
    )

    response = client.get("/alerts?limit=1")

    assert response.status_code == 200
    assert response.json() == {"count": 1, "items": [{"symbol": "ETHUSDT"}]}


def test_publish_analytics_input_requires_a_metric_and_timezone():
    from pydantic import ValidationError

    assert PublishAnalyticsInput(views=0).valid_snapshot()
    assert not PublishAnalyticsInput().valid_snapshot()
    with pytest.raises(ValidationError):
        PublishAnalyticsInput(views=-1)
    assert PublishAnalyticsInput(collected_at=datetime.now(UTC)).collected_at.tzinfo


def test_market_overview_pagination_filters_and_search():
    client = make_client()
    runtime = client.app.state.runtime
    runtime.latest = {
        ("spot", "BTCUSDT"): {
            "price": 100,
            "monitoring_tier": "deep",
            "monitoring_score": 90,
        },
        ("spot", "ETHUSDT"): {
            "price": 50,
            "monitoring_tier": "light",
            "monitoring_score": 70,
        },
        ("futures", "BTCUSDT"): {
            "price": 101,
            "monitoring_tier": "advanced",
            "monitoring_score": 95,
        },
    }
    response = client.get("/market/overview?market_type=spot&tier=deep&search=BTC&limit=1&offset=0")
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["items"][0]["symbol"] == "BTCUSDT"
    assert client.get("/market/overview?sort_by=secret").status_code == 422


def test_phase_two_api_endpoints():
    client = make_client()
    runtime = client.app.state.runtime
    book = LocalOrderBook("spot", "BTCUSDT")
    book.load_snapshot(100, [["99", "10"]], [["101", "10"]])
    book.status = "synchronized"
    runtime.orderbooks = type(
        "Books",
        (),
        {
            "get": lambda self, market, symbol: book,
            "diagnostics": lambda self: {
                "requested": 1,
                "synchronized": 1,
                "books": [book.state()],
            },
        },
    )()
    runtime.liquidity = LiquidityEngine()
    runtime.liquidity_queue = asyncio.Queue(maxsize=10)
    runtime.liquidity_drops = 0
    runtime.liquidity_storage_errors = 0
    runtime.liquidity.analyze(book)
    runtime.large_trades = LargeTradeEngine()
    runtime.liquidations = LiquidationEngine()
    runtime.spot_futures = SpotFuturesEngine()
    runtime.advanced_symbols = {"spot": {"BTCUSDT"}, "futures": set()}

    assert client.get("/orderbook/spot/BTCUSDT?levels=1").status_code == 200
    metrics = client.get("/orderbook/spot/BTCUSDT/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["metrics"]["mid_price"] == 100
    assert client.get("/liquidity/spot/BTCUSDT").status_code == 200
    assert client.get("/liquidity/spot/BTCUSDT/shifts").status_code == 200
    assert client.get("/liquidity/rankings/walls?limit=10").status_code == 200
    assert client.get("/liquidity/rankings/withdrawals").status_code == 200
    assert client.get("/liquidity/rankings/vacuums").status_code == 200
    assert client.get("/diagnostics/liquidity").status_code == 200
    assert client.get("/liquidity/invalid/BTCUSDT").status_code == 422
    assert client.get("/liquidity/spot/BTCUSDT/walls?side=wrong").status_code == 422
    assert client.get("/large-trades?limit=10").status_code == 200
    assert client.get("/liquidations").status_code == 200
    assert client.get("/advanced-monitoring").json()["spot"] == ["BTCUSDT"]
    assert client.get("/diagnostics/orderbooks").json()["synchronized"] == 1
