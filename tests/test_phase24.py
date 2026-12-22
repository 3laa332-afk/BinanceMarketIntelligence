from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import router
from app.engines.spot_futures_engine import (
    LeadLagEngine,
    MarketPairMatcher,
    SpotFuturesBasisEngine,
    SpotFuturesEngine,
)
from app.models.market import utc_from_ms
from app.storage.database import Database
from dashboard.cross_market_presentation import (
    cross_market_card,
    format_cross_market_price,
    format_pairs,
    format_samples,
    format_seconds,
)


@dataclass
class Market:
    market_type: str
    symbol: str
    base_asset: str
    quote_asset: str
    status: str = "TRADING"
    active: bool = True


def markets() -> list[Market]:
    return [
        Market("spot", "BTCUSDT", "BTC", "USDT"),
        Market("futures", "BTCUSDT", "BTC", "USDT"),
        Market("spot", "ETHUSDT", "ETH", "USDT"),
        Market("futures", "SOLUSDT", "SOL", "USDT"),
        Market("spot", "XRPUSDC", "XRP", "USDC"),
        Market("futures", "XRPUSDT", "XRP", "USDT"),
        Market("futures", "OLDUSDT", "OLD", "USDT", status="BREAK"),
    ]


def test_pair_matcher_uses_base_and_quote_metadata():
    matcher = MarketPairMatcher()
    rows = matcher.refresh(markets())
    btc = next(row for row in rows if row.base_asset == "BTC")
    assert btc.comparable
    assert btc.spot_symbol == btc.futures_symbol == "BTCUSDT"
    assert next(row for row in rows if row.base_asset == "ETH").reason_if_not_comparable == (
        "futures_missing"
    )
    assert next(row for row in rows if row.base_asset == "SOL").reason_if_not_comparable == (
        "spot_missing"
    )
    assert not any(row.base_asset == "XRP" and row.comparable for row in rows)
    assert not any(row.base_asset == "OLD" for row in rows)


def test_pair_matcher_discovers_new_pair_without_restart():
    matcher = MarketPairMatcher()
    matcher.refresh(markets())
    updated = markets() + [Market("futures", "ETHUSDT", "ETH", "USDT")]
    matcher.refresh(updated)
    eth = matcher.symbol_pair("ETHUSDT")
    assert eth is not None and eth.comparable


def pair():
    matcher = MarketPairMatcher()
    matcher.refresh(markets())
    result = matcher.symbol_pair("BTCUSDT")
    assert result is not None
    return result


def test_basis_premium_discount_mark_and_no_annualization():
    engine = SpotFuturesBasisEngine(min_baseline_samples=1)
    now = datetime.now(UTC)
    engine.ingest("spot", "BTCUSDT", 100, now, now, "aggTrade")
    engine.ingest("futures", "BTCUSDT", 101, now, now, "aggTrade")
    engine.ingest("futures", "BTCUSDT", 100.5, now, now, "markPrice")
    premium = engine.calculate(pair(), now)
    assert premium["absolute_basis"] == pytest.approx(1)
    assert premium["basis_pct"] == pytest.approx(1)
    assert premium["basis_bps"] == pytest.approx(100)
    assert premium["mark_basis_pct"] == pytest.approx(0.5)
    assert premium["basis_state"] == "premium"
    assert premium["annualized_basis"] is None

    later = now + timedelta(milliseconds=250)
    engine.ingest("futures", "BTCUSDT", 99, later, later, "aggTrade")
    engine.ingest("spot", "BTCUSDT", 100, later, later, "aggTrade")
    assert engine.calculate(pair(), later)["basis_state"] == "discount"


@pytest.mark.parametrize(
    ("spot_age", "futures_age", "reason"),
    [(10, 0, "spot_stale"), (0, 10, "futures_stale")],
)
def test_basis_rejects_stale_sources(spot_age, futures_age, reason):
    engine = SpotFuturesBasisEngine(stale_seconds=5, min_baseline_samples=1)
    now = datetime.now(UTC)
    engine.ingest(
        "spot", "BTCUSDT", 100, now - timedelta(seconds=spot_age), now, "aggTrade"
    )
    engine.ingest(
        "futures",
        "BTCUSDT",
        100,
        now - timedelta(seconds=futures_age),
        now,
        "aggTrade",
    )
    result = engine.calculate(pair(), now)
    assert result["readiness"] == "stale"
    assert result["reason"] == reason


def test_basis_rejects_event_time_skew_and_zero_price():
    engine = SpotFuturesBasisEngine(max_source_skew_seconds=1, min_baseline_samples=1)
    now = datetime.now(UTC)
    engine.ingest("spot", "BTCUSDT", 0, now, now, "aggTrade")
    engine.ingest("spot", "BTCUSDT", 100, now, now, "aggTrade")
    engine.ingest(
        "futures", "BTCUSDT", 100, now - timedelta(seconds=2), now, "aggTrade"
    )
    result = engine.calculate(pair(), now)
    assert result["readiness"] == "partial"
    assert result["reason"] == "source_time_skew"


def test_basis_uses_fresh_mid_pair_when_last_pair_is_stale():
    engine = SpotFuturesBasisEngine(stale_seconds=5, min_baseline_samples=1)
    now = datetime.now(UTC)
    stale = now - timedelta(seconds=10)
    engine.ingest("spot", "BTCUSDT", 100, stale, now, "aggTrade")
    engine.ingest("futures", "BTCUSDT", 101, stale, now, "aggTrade")
    engine.ingest("spot", "BTCUSDT", 100.1, now, now, "bookTicker_mid")
    engine.ingest("futures", "BTCUSDT", 100.2, now, now, "orderbook_mid")
    result = engine.calculate(pair(), now)
    assert result["readiness"] == "ready"
    assert result["basis_price_source"] == "mid"
    assert result["spot_last_price"] == 100
    assert result["spot_price"] == 100.1


def test_rest_basis_freshness_matches_light_refresh_without_feeding_lead_lag():
    engine = SpotFuturesEngine()
    engine.refresh_pairs(markets())
    now = datetime.now(UTC)
    for market_type, price in (("spot", 100), ("futures", 101)):
        engine.ingest(
            market_type,
            "BTCUSDT",
            price,
            now - timedelta(seconds=60),
            now,
            "rest_ticker_last",
        )
    result = engine.update("BTCUSDT")
    assert result["basis"]["reason"] == "baseline_warmup"
    assert not engine.lead_lag.series[("spot", "BTCUSDT")]


def test_binance_timestamp_rejects_seconds_and_accepts_milliseconds():
    expected = datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)
    assert utc_from_ms(1_700_000_000_000) == expected
    with pytest.raises(ValueError, match="milliseconds"):
        utc_from_ms(1_700_000_000)


def test_unchanged_tier_refresh_keeps_lead_lag_warmup_buffers():
    engine = SpotFuturesEngine()
    engine.refresh_pairs(markets())
    engine.set_lead_lag_eligible({"BTCUSDT"})
    now = datetime.now(UTC)
    engine.ingest("spot", "BTCUSDT", 100, now, now, "aggTrade")
    engine.ingest("futures", "BTCUSDT", 101, now, now, "aggTrade")
    before = tuple(engine.lead_lag.series[("spot", "BTCUSDT")])
    engine.set_lead_lag_eligible({"BTCUSDT"})
    assert tuple(engine.lead_lag.series[("spot", "BTCUSDT")]) == before


def test_diagnostics_separate_basis_and_lead_lag_readiness():
    engine = SpotFuturesEngine()
    engine.refresh_pairs(markets())
    engine.set_lead_lag_eligible({"BTCUSDT"})
    now = datetime.now(UTC)
    for index in range(8):
        stamp = now + timedelta(milliseconds=index)
        engine.ingest("spot", "BTCUSDT", 100, stamp, stamp, "rest_ticker_last")
        engine.ingest("futures", "BTCUSDT", 101, stamp, stamp, "rest_ticker_last")
        engine.update("BTCUSDT")
    diagnostics = engine.diagnostics()
    assert "pairs_ready" not in diagnostics
    assert diagnostics["basis_pairs_ready"] == 1
    assert diagnostics["lead_lag_pairs_ready"] == 0
    assert diagnostics["lead_lag_eligible_pairs"] == 1


def _feed_lagged(engine: LeadLagEngine, leader: str) -> datetime:
    now = datetime.now(UTC)
    start = now - timedelta(seconds=30)
    returns = [0.0015 * math.sin(index * 0.71) + 0.0007 * math.cos(index * 0.19) for index in range(125)]
    spot_price = futures_price = 100.0
    delay = 4
    for index in range(125):
        spot_return = returns[index - delay] if leader == "futures" and index >= delay else (
            returns[index] if leader == "spot" else 0
        )
        futures_return = returns[index - delay] if leader == "spot" and index >= delay else (
            returns[index] if leader == "futures" else 0
        )
        spot_price *= math.exp(spot_return)
        futures_price *= math.exp(futures_return)
        stamp = start + timedelta(milliseconds=index * 250)
        engine.ingest("spot", "BTCUSDT", spot_price, stamp, stamp, "aggTrade")
        engine.ingest("futures", "BTCUSDT", futures_price, stamp, stamp, "aggTrade")
    return start + timedelta(milliseconds=124 * 250)


@pytest.mark.parametrize(
    ("source_leader", "expected"), [("spot", "spot_leads"), ("futures", "futures_leads")]
)
def test_lead_lag_uses_returns_event_time_and_hysteresis(source_leader, expected):
    engine = LeadLagEngine(
        grid_ms=250, min_samples=20, min_coverage=0.5, stale_seconds=5
    )
    now = _feed_lagged(engine, source_leader)
    first = engine.analyze(pair(), 30, now)
    second = engine.analyze(pair(), 30, now)
    assert first["leader"] == "inconclusive"
    assert second["leader"] == expected
    assert second["uses_returns"] is True
    assert second["time_basis"] == "exchange_event_time"
    assert second["best_lag_ms"] == 1000
    assert second["improvement"] > 0.05


def test_lead_lag_rejects_missing_coverage_and_bounds_memory():
    engine = LeadLagEngine(max_points=10, min_samples=8)
    now = datetime.now(UTC)
    for index in range(20):
        stamp = now + timedelta(milliseconds=index * 250)
        engine.ingest("spot", "BTCUSDT", 100 + index, stamp, stamp, "aggTrade")
    assert len(engine.series[("spot", "BTCUSDT")]) == 10
    result = engine.analyze(pair(), 30, now + timedelta(seconds=5))
    assert result["readiness"] in {"warming_up", "stale"}
    assert result["leader"] == "inconclusive"


def test_lead_lag_grid_scans_recent_samples_backwards_and_keeps_latest_bucket_value():
    engine = LeadLagEngine(grid_ms=1000)
    now = datetime.now(UTC).replace(microsecond=0)
    for index in range(1000):
        stamp = now - timedelta(seconds=999 - index)
        engine.ingest("spot", "BTCUSDT", 100 + index, stamp, stamp, "aggTrade")

    grid = engine._grid(engine.series[("spot", "BTCUSDT")], now - timedelta(seconds=9), now)

    assert len(grid) == 10
    assert grid[max(grid)].price == 1099
    assert grid[min(grid)].price == 1090


def test_cross_market_card_is_arabic_ltr_and_has_causality_warning():
    card = cross_market_card(
        {
            "symbol": "BTCUSDT",
            "readiness": "ready",
            "basis": {
                "spot_price": 100,
                "futures_price": 101,
                "absolute_basis": 1,
                "basis_pct": 1,
                "basis_bps": 100,
                "basis_state": "premium",
                "spot_source_age_seconds": 0.5,
            },
            "lead_lag": {
                "leader": "spot_leads",
                "best_lag_ms": 1000,
                "evidence_score": 72,
                "sample_count": 120,
            },
            "description": "مرشح سبق إحصائي ضمن العينة.",
        }
    )
    fields = {field.label: field for field in card.fields}
    assert fields["نسبة الفارق"].value == "+1.0000%"
    assert fields["الفارق بالنقاط الأساسية"].value == "+100.00 نقطة أساس"
    assert all(field.value not in {"None", "null"} for field in card.fields)
    assert "لا يثبت السببية" in card.interpretation
    assert "BUY" not in card.interpretation and "SELL" not in card.interpretation


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (63979.895, "63,979.90"),
        (3210.5, "3,210.50"),
        (12.3456, "12.3456"),
        (0.003104, "0.003104"),
        (0.000000123456, "0.0000001235"),
    ],
)
def test_cross_market_prices_use_dynamic_display_precision(value, expected):
    rendered = format_cross_market_price(value)
    assert rendered == expected
    assert not rendered.endswith("00000")


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, "0 عينة"), (1, "عينة واحدة"), (2, "عينتان"), (7, "7 عينات"), (10, "10 عينات"), (11, "11 عينة")],
)
def test_arabic_sample_count(value, expected):
    assert format_samples(value) == expected
    assert "10 عينة" not in format_samples(10)


def test_arabic_seconds_and_pairs_are_grammatical():
    assert format_seconds(1) == "ثانية واحدة"
    assert format_seconds(2) == "ثانيتان"
    assert format_seconds(17.84) == "17.84 ثانية"
    assert format_pairs(0) == "0 زوج"
    assert format_pairs(1) == "زوج واحد"
    assert format_pairs(2) == "زوجان"
    assert format_pairs(7) == "7 أزواج"
    assert format_pairs(11) == "11 زوجًا"


def test_warmup_card_has_no_score_or_english_phase_names():
    card = cross_market_card(
        {
            "symbol": "APXUSDT",
            "basis": {
                "readiness": "ready",
                "spot_price": 0.123456,
                "futures_price": 0.123395,
                "absolute_basis": -0.000061,
                "basis_pct": -0.0495,
                "basis_bps": -4.95,
                "spot_source_age_seconds": 17.84,
            },
            "lead_lag": {
                "readiness": "warming_up",
                "leader": "inconclusive",
                "sample_count": 10,
                "evidence_score": 0,
            },
            "missing_data": ["lead_lag"],
        }
    )
    fields = {field.label: field.value for field in card.fields}
    assert card.subtitle == "المقارنة السعرية جاهزة"
    assert fields["جودة الدليل"] == "غير محسوبة بعد"
    assert fields["عدد العينات"] == "10 عينات"
    assert fields["الفارق بالنقاط الأساسية"] == "-4.95 نقطة أساس"
    assert fields["عمر بيانات السوق الفوري"] == "17.84 ثانية"
    text = " ".join(
        [card.title, card.subtitle, card.interpretation]
        + [item for pair in fields.items() for item in pair]
    )
    assert "البيانات الناقصة: تحليل السبق" not in text
    assert "Basis" not in text
    assert "Lead/Lag" not in text
    assert "0/100" not in text


def test_light_pair_explains_zero_lead_lag_samples_without_claiming_failure():
    card = cross_market_card(
        {
            "symbol": "LTCUSDT",
            "lead_lag_eligible": False,
            "basis": {
                "readiness": "ready",
                "spot_price": 45.21,
                "futures_price": 45.20,
                "sample_count": 11,
            },
            "lead_lag": {
                "readiness": "warming_up",
                "sample_count": 0,
                "evidence_score": 0,
            },
            "missing_data": ["lead_lag"],
        }
    )
    fields = {field.label: field.value for field in card.fields}
    assert card.subtitle == "المقارنة السعرية جاهزة"
    assert "غير مفعّل لهذا الزوج" in fields["حالة اكتمال البيانات"]
    assert "لا يُنتظر ارتفاع عدد عيناته" in fields["حالة اكتمال البيانات"]
    assert fields["جودة الدليل"] == "غير محسوبة بعد"


def test_cross_market_flow_missing_values_are_not_opposing_evidence():
    incomplete = SpotFuturesEngine.describe_flow(
        {"delta": 10, "cvd": None, "trade_rate": 2},
        {"delta": 20, "cvd": 5, "trade_rate": 5},
    )
    assert incomplete["state"] == "incomplete_data"
    assert incomplete["activity_state"] == "futures_more_active"
    assert incomplete["missing_data"] == ["spot_cvd"]
    aligned = SpotFuturesEngine.describe_flow(
        {"delta": 10, "cvd": 4, "trade_rate": 5},
        {"delta": 20, "cvd": 5, "trade_rate": 5},
    )
    assert aligned["state"] == "aligned_flow"


def test_cross_market_api_pagination_filters_sorting_and_details():
    engine = SpotFuturesEngine()
    engine.refresh_pairs(markets())
    engine.states["BTCUSDT"] = {
        "symbol": "BTCUSDT",
        "readiness": "ready",
        "basis": {"basis_pct": 1.0, "basis_state": "premium"},
        "lead_lag": {
            "leader": "spot_leads",
            "evidence_score": 70,
            "best_lag_ms": 1000,
        },
    }
    engine.basis.states["BTCUSDT"] = engine.states["BTCUSDT"]["basis"]
    engine.lead_lag.states[("BTCUSDT", 60)] = engine.states["BTCUSDT"]["lead_lag"]
    runtime = type(
        "Runtime",
        (),
        {
            "spot_futures": engine,
            "cross_market_queue": asyncio.Queue(maxsize=10),
            "cross_market_storage_errors": 0,
            "database": type("Database", (), {"errors": 0})(),
        },
    )()
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = runtime
    client = TestClient(app)
    assert client.get("/cross-market/stats").status_code == 200
    pairs = client.get("/cross-market/pairs?comparable=true&search=BTC&limit=1").json()
    assert pairs["count"] == 1
    basis = client.get("/cross-market/basis?basis_state=premium").json()
    assert basis["items"][0]["basis"]["basis_pct"] == 1.0
    lead = client.get("/cross-market/lead-lag?leader=spot_leads&window=60").json()
    assert lead["count"] == 1
    assert client.get("/cross-market/basis/BTCUSDT").status_code == 200
    assert client.get("/cross-market/lead-lag/BTCUSDT?window=60").status_code == 200
    assert client.get("/cross-market/states?search=BTC&limit=1").status_code == 200
    assert client.get("/cross-market/diagnostics").status_code == 200


@pytest.mark.asyncio
async def test_phase24_sqlite_migration_and_batch_write():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    now = datetime.now(UTC)
    payload = {
        "state": "inconclusive",
        "basis": {"basis_pct": 0.1},
        "lead_lag": {"window_seconds": 60, "evidence_score": 42},
    }
    await database.save_many(
        [
            {
                "kind": "spot_futures_pair",
                "market_type": "cross_market",
                "symbol": "BTCUSDT",
                "event_time": now,
                "payload": {"comparable": True},
            },
            {
                "kind": "cross_market_state",
                "market_type": "cross_market",
                "symbol": "BTCUSDT",
                "event_time": now,
                "payload": payload,
                "value": 0.1,
            }
        ]
    )
    async with database.sessions() as session:
        counts = {
            table: await session.scalar(text(f"SELECT COUNT(*) FROM {table}"))
            for table in (
                "spot_futures_pairs",
                "basis_snapshots",
                "lead_lag_snapshots",
                "cross_market_states",
            )
        }
    assert counts == {
        "spot_futures_pairs": 1,
        "basis_snapshots": 1,
        "lead_lag_snapshots": 1,
        "cross_market_states": 1,
    }
    assert database.errors == 0
    await database.close()
