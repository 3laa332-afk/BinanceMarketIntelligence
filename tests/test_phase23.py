from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import text

from app.api.routes import router
from app.engines.derivatives_engine import DerivativesEngine
from app.engines.derivatives_state_engine import describe_derivatives
from app.engines.large_trade_engine import LargeTradeEngine
from app.engines.liquidation_engine import LiquidationEngine
from app.models.market import LiquidationEvent, NormalizedTrade
from app.normalization.binance import normalize_message
from app.storage.database import Database
from dashboard.phase23_presentation import (
    cluster_card,
    derivatives_card,
    large_trade_card,
    liquidation_card,
)

NOW = datetime.now(UTC)


def trade(
    value: float,
    *,
    side: str = "buy",
    seconds: float = 0,
    market: str = "spot",
) -> NormalizedTrade:
    return NormalizedTrade(
        market_type=market,
        symbol="BTCUSDT",
        event_time=NOW + timedelta(seconds=seconds),
        receive_time=NOW + timedelta(seconds=seconds, milliseconds=5),
        source="fixture",
        trade_id=int(value + seconds * 100),
        price=100,
        quantity=value / 100,
        quote_quantity=value,
        max_quote_quantity=value,
        side=side,
    )


def warm_large_engine(engine: LargeTradeEngine, count: int = 20) -> None:
    for index in range(count):
        assert engine.ingest(trade(900 + index * 10, seconds=index / 100)) is None


def liquidation(
    value: float = 50_000,
    *,
    side: str = "sell",
    seconds: float = 0,
) -> LiquidationEvent:
    return LiquidationEvent(
        market_type="futures",
        symbol="BTCUSDT",
        event_time=NOW + timedelta(seconds=seconds),
        receive_time=NOW + timedelta(seconds=seconds, milliseconds=5),
        source="fixture",
        liquidation_id=f"liq-{side}-{seconds}",
        side=side,
        liquidated_position_side={"sell": "long", "buy": "short"}.get(side, "unknown"),
        price=100,
        average_price=100,
        quantity=value / 100,
        filled_quantity=value / 100,
        quote_quantity=value,
        order_status="FILLED",
        time_in_force="IOC",
    )


def test_large_trade_baseline_warmup_median_mad_and_quantiles():
    engine = LargeTradeEngine(min_samples=20, max_samples=25)
    warm_large_engine(engine)
    baseline = engine.baseline("spot", "BTCUSDT")
    assert baseline["baseline_status"] == "ready"
    assert baseline["sample_count"] == 20
    assert baseline["threshold_p90"] < baseline["threshold_p95"]
    assert baseline["threshold_p95"] <= baseline["threshold_p99"]
    assert baseline["median_notional"] > 0
    assert baseline["mad"] > 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5_000, "large_trade"),
        (12_000, "very_large_trade"),
        (30_000, "extreme_trade"),
    ],
)
def test_large_trade_severity_classes(value, expected):
    engine = LargeTradeEngine()
    warm_large_engine(engine)
    event = engine.ingest(trade(value, seconds=1))
    assert event is not None
    assert event.event_type == expected
    assert event.percentile >= 95
    assert event.baseline_samples == 20


def test_normal_trade_is_rejected_and_memory_is_bounded():
    engine = LargeTradeEngine(max_samples=25)
    warm_large_engine(engine)
    assert engine.ingest(trade(1_050, seconds=1)) is None
    for index in range(100):
        engine.ingest(trade(1_000 + index % 5, seconds=2 + index / 100))
    assert len(engine.sizes[("spot", "BTCUSDT")]) == 25


@pytest.mark.parametrize(("maker", "side"), [(False, "buy"), (True, "sell")])
def test_aggtrade_aggressive_side_mapping(maker, side):
    event = normalize_message(
        {
            "e": "aggTrade",
            "E": 1_700_000_000_000,
            "T": 1_700_000_000_000,
            "s": "BTCUSDT",
            "a": 42,
            "p": "100",
            "q": "2",
            "m": maker,
        },
        "futures",
    )
    assert event.side == side


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_trade_clusters_require_time_direction_and_value(side):
    engine = LargeTradeEngine()
    warm_large_engine(engine)
    first = engine.ingest(trade(5_000, side=side, seconds=1))
    second = engine.ingest(trade(5_100, side=side, seconds=2))
    third = engine.ingest(trade(5_200, side=side, seconds=3))
    assert first and second and third
    assert third.event_type == f"aggressive_{side}_cluster"
    assert engine.latest_clusters()[0]["trade_count"] == 3


def test_possible_absorption_requires_healthy_orderbook():
    engine = LargeTradeEngine()
    warm_large_engine(engine)
    context = {
        "orderbook_quality": "healthy",
        "nearby_depth_usdt": 100_000,
    }
    for second in (1, 2, 3):
        engine.ingest(trade(5_000, seconds=second), context)
    assert engine.latest_clusters()[0]["absorption"] == "possible_buy_absorption"

    other = LargeTradeEngine()
    warm_large_engine(other)
    for second in (1, 2, 3):
        other.ingest(trade(5_000, seconds=second), {"orderbook_quality": "stale"})
    assert other.latest_clusters()[0]["absorption"] == "unclear"


def test_force_order_official_payload_parsing_and_side_mapping():
    payload = {
        "e": "forceOrder",
        "E": 1_700_000_000_000,
        "o": {
            "s": "BTCUSDT",
            "S": "SELL",
            "o": "LIMIT",
            "f": "IOC",
            "q": "2",
            "p": "100",
            "ap": "101",
            "X": "FILLED",
            "l": "2",
            "z": "1.5",
            "T": 1_700_000_000_001,
        },
    }
    event = normalize_message(payload, "futures")
    assert event.liquidated_position_side == "long"
    assert event.quote_quantity == pytest.approx(151.5)
    assert event.filled_quantity == 1.5
    payload["o"]["S"] = "BUY"
    assert normalize_message(payload, "futures").liquidated_position_side == "short"
    payload["o"]["S"] = "UNKNOWN"
    assert normalize_message(payload, "futures").liquidated_position_side == "unknown"


def test_liquidation_windows_imbalance_and_no_synthetic_events():
    engine = LiquidationEngine(min_baseline_samples=3)
    for index in range(3):
        result = engine.ingest(liquidation(seconds=index))
    assert set(result["windows"]) == {"10", "60", "300", "900"}
    assert result["windows"]["60"]["long_liquidations"] == 150_000
    assert result["windows"]["60"]["imbalance"] == -1
    empty = LiquidationEngine()
    assert empty.latest_events() == []
    assert empty.aggregates() == []


def test_liquidation_burst_severe_and_cascade_require_evidence():
    engine = LiquidationEngine(min_baseline_samples=3)
    result = None
    for index in range(10):
        result = engine.ingest(
            liquidation(100_000, seconds=index),
            {"price_change_pct": -1.0, "nearby_depth_usdt": 500_000},
        )
    minute = result["windows"]["60"]
    assert minute["burst"]
    assert minute["severe_burst"]
    assert minute["possible_cascade"]
    insufficient = LiquidationEngine(min_baseline_samples=20)
    for index in range(8):
        result = insufficient.ingest(
            liquidation(100_000, seconds=index), {"price_change_pct": -1.0}
        )
    assert not result["windows"]["60"]["possible_cascade"]


def test_oi_history_changes_windows_and_is_bounded():
    engine = DerivativesEngine(max_samples=4)
    engine.ingest_open_interest("BTCUSDT", 100, 100, NOW)
    result = engine.ingest_open_interest("BTCUSDT", 110, 101, NOW + timedelta(seconds=60))
    assert result["open_interest_change_absolute"] == 10
    assert result["open_interest_change_pct"] == 10
    assert result["oi_sample_count"] == 2
    for index in range(5):
        engine.ingest_open_interest(
            "BTCUSDT", 120 + index, 102, NOW + timedelta(seconds=70 + index)
        )
    assert len(engine.oi_history["BTCUSDT"]) == 4


def test_funding_history_percentile_extremes_and_freshness():
    engine = DerivativesEngine()
    engine.ingest_funding("BTCUSDT", 0.0, NOW)
    result = engine.ingest_funding("BTCUSDT", 0.002, NOW + timedelta(seconds=1))
    assert result["funding_state"] == "extreme_positive"
    assert result["funding_percentile"] == 100
    result = engine.ingest_funding("BTCUSDT", -0.002, NOW + timedelta(seconds=2))
    assert result["funding_state"] == "extreme_negative"


@pytest.mark.parametrize(
    ("price", "oi", "state"),
    [
        (1, 1, "بناء مراكز جديدة محتمل أثناء الصعود"),
        (1, -1, "إغلاق مراكز Short أو تخفيف مراكز محتمل"),
        (-1, 1, "بناء مراكز جديدة محتمل أثناء الهبوط"),
        (-1, -1, "إغلاق مراكز Long أو تخفيف مراكز محتمل"),
    ],
)
def test_derivatives_price_oi_states(price, oi, state):
    result = describe_derivatives(
        {
            "price_change_pct": price,
            "open_interest_change_pct": oi,
            "cvd": 0,
            "funding_rate": 0,
            "oi_sample_count": 4,
        }
    )
    assert result["state"] == state
    assert result["evidence_score"] < 100


def test_derivatives_divergence_crowding_liquidation_missing_and_stale():
    divergence = describe_derivatives(
        {
            "price_change_pct": 1,
            "open_interest_change_pct": 1,
            "cvd": -10,
            "funding_rate": 0,
        }
    )
    assert divergence["divergences"]
    crowded = describe_derivatives(
        {
            "price_change_pct": 1,
            "open_interest_change_pct": 1,
            "open_interest_zscore": 3,
            "cvd": 10,
            "funding_rate": 0.002,
        }
    )
    assert crowded["state"] == "ازدحام اتجاهي محتمل"
    liquidated = describe_derivatives(
        {
            "price_change_pct": -1,
            "open_interest_change_pct": -1,
            "cvd": -10,
            "funding_rate": 0,
            "liquidations_1m": 2_000_000,
        }
    )
    assert liquidated["liquidation_led_possible"]
    missing = describe_derivatives({})
    assert missing["state"] == "بيانات غير كافية"
    assert missing["missing_data"]
    stale = describe_derivatives(
        {
            "price_change_pct": 1,
            "open_interest_change_pct": 1,
            "cvd": 1,
            "funding_rate": 0,
            "oi_freshness": "stale",
        }
    )
    assert stale["state"] == "بيانات غير كافية"


@pytest.mark.asyncio
async def test_phase23_sqlite_migration_and_batch_write(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'phase23.db'}")
    await database.initialize()
    insert_statements = []

    def capture_insert(_connection, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("INSERT INTO"):
            insert_statements.append(statement)

    sqlalchemy_event.listen(
        database.engine.sync_engine, "before_cursor_execute", capture_insert
    )
    try:
        await database.save_many(
            [
                {
                    "kind": "large_trade",
                    "market_type": "spot",
                    "symbol": "BTCUSDT",
                    "event_time": NOW,
                    "value": 50_000,
                    "payload": {
                        "event_id": "event-1",
                        "severity": "large",
                        "notional_usdt": 50_000,
                    },
                }
            ]
        )
    finally:
        sqlalchemy_event.remove(
            database.engine.sync_engine, "before_cursor_execute", capture_insert
        )
    async with database.engine.connect() as connection:
        tables = (
            await connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name='phase23_records'")
            )
        ).all()
        count = (
            await connection.execute(text("SELECT COUNT(*) FROM phase23_records"))
        ).scalar_one()
    await database.close()
    assert tables
    assert count == 1
    assert insert_statements
    assert all("RETURNING" not in statement.upper() for statement in insert_statements)


def test_phase23_arabic_cards_have_no_none_ids_or_execution_language():
    cards = [
        large_trade_card(
            {
                "symbol": "BTCUSDT",
                "market_type": "spot",
                "aggressive_side": "buy",
                "notional_usdt": 50_000,
                "price": 100,
                "size_vs_median": 5,
                "severity": "large",
                "event_time": NOW,
            }
        ),
        cluster_card(
            {
                "symbol": "BTCUSDT",
                "market_type": "futures",
                "aggressive_side": "sell",
                "trade_count": 3,
                "total_notional_usdt": 100_000,
                "delta": -100_000,
                "absorption": "unclear",
            }
        ),
        liquidation_card(liquidation().model_dump(mode="json")),
        derivatives_card(
            {
                "symbol": "BTCUSDT",
                "state": {"price_change_pct": 1, "funding_rate": 0},
                "description": {
                    "state": "حالة غير واضحة",
                    "evidence_score": 50,
                },
            }
        ),
    ]
    rendered = " ".join(
        value
        for card in cards
        for value in (
            card.title,
            card.subtitle,
            card.interpretation,
            *(field.value for field in card.fields),
        )
    )
    assert "None" not in rendered
    assert "null" not in rendered
    assert "event_id" not in rendered
    assert "..." not in rendered
    assert "Long الآن" not in rendered
    assert "Short الآن" not in rendered


def test_phase23_api_routes_pagination_rankings_and_diagnostics():
    class Runtime:
        def __init__(self):
            self.large_trades = LargeTradeEngine()
            warm_large_engine(self.large_trades)
            self.large_trades.ingest(trade(5_000, seconds=1))
            self.liquidations = LiquidationEngine()
            self.liquidations.ingest(liquidation())
            self.derivatives = DerivativesEngine()
            self.derivatives.ingest_open_interest("BTCUSDT", 100, 100, NOW)
            self.latest = {
                ("futures", "BTCUSDT"): {
                    "price_change_pct": 1,
                    "open_interest_change_pct": 2,
                    "open_interest_zscore": 3,
                    "oi_freshness": "live",
                    "funding_rate": 0.002,
                    "funding_freshness": "live",
                    "cvd": 10,
                }
            }
            self.large_trade_queue = asyncio.Queue(maxsize=10)
            self.large_trade_backpressure_count = 0
            self.large_trade_storage_errors = 0
            queue = asyncio.Queue(maxsize=10)
            self.ws = type(
                "WS",
                (),
                {
                    "critical_queue": queue,
                    "derivatives_queue": queue,
                    "diagnostics": lambda self: {
                        "stream_totals": [
                            {
                                "market_type": "futures",
                                "stream": "forceOrder",
                                "coalesced": 0,
                                "backpressure_count": 0,
                                "oldest_age": 0.0,
                                "latency": 1.5,
                            },
                            {
                                "market_type": "futures",
                                "stream": "markPriceUpdate",
                                "coalesced": 2,
                                "backpressure_count": 0,
                                "oldest_age": 0.0,
                                "latency": 2.5,
                            },
                        ]
                    },
                },
            )()
            self.database = type("Database", (), {"errors": 0})()

    app = FastAPI()
    app.include_router(router)
    app.state.runtime = Runtime()
    client = TestClient(app)
    assert client.get("/large-trades?limit=1").json()["count"] == 1
    assert client.get("/large-trades/spot/BTCUSDT").json()["items"][0]["symbol"] == "BTCUSDT"
    assert client.get("/trade-clusters").status_code == 200
    assert client.get("/liquidations/BTCUSDT").json()["count"] == 1
    assert client.get("/liquidations/aggregates?window=60").status_code == 200
    assert client.get("/liquidations/aggregates?window=7").status_code == 422
    assert client.get("/derivatives/rankings/oi-change").json()["count"] == 1
    assert client.get("/derivatives/rankings/funding").json()["count"] == 1
    assert client.get("/derivatives/rankings/crowding").json()["count"] == 1
    assert client.get("/derivatives/BTCUSDT").status_code == 200
    assert client.get("/diagnostics/large-trades").status_code == 200
    liquidation_diagnostics = client.get("/diagnostics/liquidations")
    assert liquidation_diagnostics.status_code == 200
    assert liquidation_diagnostics.json()["processing_latency"] == 1.5
    derivatives_diagnostics = client.get("/diagnostics/derivatives")
    assert derivatives_diagnostics.status_code == 200
    assert derivatives_diagnostics.json()["processing_latency"] == 2.5
