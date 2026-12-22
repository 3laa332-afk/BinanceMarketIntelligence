import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.content_engine.models import EventType, EvidenceItem, MarketContentEvent
from app.content_engine.writer.config import ContentWriterConfig
from app.content_engine.writer.engine import ComplianceGuard, ConsistencyChecker
from app.content_engine.writer.service import ContentWriterService
from app.content_engine.writer.trade_scenarios import (
    TradeScenarioBuilder,
    is_valid_trade_scenario,
    price_tokens,
    render_trade_scenario,
)


def candles(now, *, market="futures", direction="bullish", count=21):
    rows = []
    start = now - timedelta(minutes=count)
    for index in range(count):
        opened = start + timedelta(minutes=index)
        closed = opened + timedelta(minutes=1)
        row = {
            "symbol": "BTCUSDT",
            "market_type": market,
            "interval": "1m",
            "open_time": opened.isoformat(),
            "close_time": closed.isoformat(),
            "high": 102,
            "low": 98,
            "close": 100,
            "closed": True,
        }
        if index == count - 1:
            row.update(
                {"high": 104.5, "low": 99.5, "close": 104}
                if direction == "bullish"
                else {"high": 100.5, "low": 95.5, "close": 96}
            )
        rows.append(row)
    return rows


def make_scenario(direction="bullish", market="futures"):
    now = datetime.now(UTC)
    rows = candles(now, market=market, direction=direction)
    if direction == "bearish":
        rows[-1]["close"] = 96
    return TradeScenarioBuilder().build(
        symbol="BTCUSDT",
        market=market,
        direction=direction,
        candles=rows,
        now=now,
    )


def gap_one_candle(rows):
    rows[10]["open_time"] = (
        datetime.fromisoformat(rows[10]["open_time"]) - timedelta(minutes=3)
    ).isoformat()
    return rows


@pytest.mark.parametrize(
    ("direction", "market"),
    [("bullish", "spot"), ("bullish", "futures"), ("bearish", "futures")],
)
def test_scenario_has_verified_breakout_levels_and_expiry(direction, market):
    scenario = make_scenario(direction, market)

    assert is_valid_trade_scenario(scenario)
    assert scenario["market"] == market
    assert scenario["direction"] == direction
    assert scenario["expires_at"]
    assert len(price_tokens(scenario)) == 4
    text = render_trade_scenario(scenario)
    assert "$BTC" in text
    assert "عمولة" not in text
    assert "سيناريو آلي مشروط" in text
    assert not ComplianceGuard().check(
        text, allow_trade_scenario=True
    )


def test_no_short_recommendation_is_generated_for_spot_market():
    assert make_scenario("bearish", "spot") is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda rows: rows[:20],
        lambda rows: [dict(rows[-1], closed=False) for _ in rows],
        gap_one_candle,
        lambda rows: [
            dict(row, close_time=(datetime.now(UTC) - timedelta(minutes=4)).isoformat())
            for row in rows
        ],
    ],
)
def test_insufficient_gapped_or_stale_candles_do_not_create_scenario(mutate):
    now = datetime.now(UTC)
    rows = mutate(candles(now))

    assert TradeScenarioBuilder().build(
        symbol="BTCUSDT",
        market="futures",
        direction="bullish",
        candles=rows,
        now=now,
    ) is None


def test_no_scenario_when_breakout_did_not_close_beyond_trigger():
    now = datetime.now(UTC)
    rows = candles(now)
    rows[-1]["close"] = 101

    assert TradeScenarioBuilder().build(
        symbol="BTCUSDT",
        market="futures",
        direction="bullish",
        candles=rows,
        now=now,
    ) is None


def test_trade_scenario_words_do_not_allow_unrelated_trading_commands():
    scenario = make_scenario()
    text = render_trade_scenario(scenario)

    violations = ComplianceGuard().check(
        f"{text}\nاشتر الآن", allow_trade_scenario=True
    )
    assert any(item.startswith("forbidden:") for item in violations)


def test_trade_levels_are_the_only_additional_numbers_allowed():
    scenario = make_scenario()
    source_event = SimpleNamespace(
        symbol="BTCUSDT",
        market="futures",
        event_type=SimpleNamespace(value="LARGE_TRADE_CLUSTER"),
    )
    text = render_trade_scenario(scenario) + "\n$BTC 999999"

    violations = ConsistencyChecker().check(
        text,
        [],
        source_event,
        price_tokens(scenario),
    )
    assert "unregistered_number:999999" in violations
    assert not any(
        item.startswith("unregistered_number:")
        and item.split(":", 1)[1] in price_tokens(scenario)
        for item in violations
    )


def test_scenario_is_inserted_before_final_hashtags_without_duplication():
    scenario = make_scenario()
    payload = {
        "headline": "$BTC",
        "hook": "قراءة للسوق",
        "body": "قراءة السوق.\n\nالخلاصة.",
        "closing": "الخلاصة.",
        "hashtags": ["#BTC", "#تحليل_السوق"],
        "full_text": "$BTC\n\nقراءة السوق.\n\nالخلاصة.\n\n#BTC #تحليل_السوق",
        "final_rendered_text": "$BTC\n\nقراءة السوق.\n\nالخلاصة.\n\n#BTC #تحليل_السوق",
    }

    updated = ContentWriterService._append_trade_scenario(payload, scenario)
    text = updated["final_rendered_text"]

    assert text.count("سيناريو صفقة مقترح") == 1
    assert text.index("سيناريو صفقة مقترح") < text.index("#BTC #تحليل_السوق")
    assert text.endswith("#BTC #تحليل_السوق")
    assert "$BTC" in text
    assert "عمولة" not in text


@pytest.mark.asyncio
async def test_writer_persists_a_scenario_only_with_source_candles_and_coin_tag():
    now = datetime.now(UTC)
    evidence = [
        EvidenceItem(
            evidence_id=f"ev-{kind}",
            event_id="event-live",
            evidence_type=kind,
            source_module=group,
            source_group=group,
            source_market="futures",
            symbol="BTCUSDT",
            observed_at=now,
            source_event_time=now,
            value=value,
            unit=unit,
            direction="bullish",
            contribution_score=85,
            reliability_score=90,
            freshness_seconds=1,
            freshness_status="fresh",
            readiness_status="ready",
            relation="supports",
            explanation_ar="قراءة مرصودة",
            calculation_version="3.1",
        )
        for kind, group, value, unit in (
            ("price", "price", 100, "USDT"),
            ("price_change_24h", "market_momentum", 1.2, "%"),
            ("quote_volume_24h", "market_activity", 100_000, "USDT"),
            ("delta", "trade_flow", 2_000, "USDT"),
        )
    ]
    source_event = MarketContentEvent(
        event_id="event-live",
        symbol="BTCUSDT",
        market="futures",
        event_type=EventType.TREND_MARKET_READING,
        detected_at=now,
        event_time=now,
        window_start=now - timedelta(minutes=5),
        window_end=now,
        direction="bullish",
        title_hint="",
        summary_hint="",
        event_score=82,
        confidence_score=84,
        data_completeness=100,
        freshness_status="fresh",
        evidence_count=len(evidence),
        supporting_evidence_count=len(evidence),
        conflicting_evidence_count=0,
        readiness_status="ready",
        severity="medium",
        status="accepted",
        calculation_version="3.1",
        evidence=evidence,
    )

    class EventRepository:
        async def get(self, _event_id):
            return source_event.model_dump(
                mode="json", exclude={"evidence", "score_breakdown", "conflicts"}
            )

        async def evidence(self, _event_id):
            return [item.model_dump(mode="json") for item in evidence]

        async def score_breakdown(self, _event_id):
            return []

        async def conflicts(self, _event_id):
            return []

    class Database:
        async def latest(self, **_filters):
            return candles(now)

    runtime = SimpleNamespace(
        database=Database(),
        content_events=SimpleNamespace(repository=EventRepository()),
    )
    service = ContentWriterService(runtime, ContentWriterConfig())
    saved = []

    async def save(draft, preferred=True):
        saved.append(draft)

    service.repository.save = save
    draft = await service.generate(
        "event-live",
        history={"drafts": [], "published": []},
    )

    assert draft.status.value == "accepted"
    assert draft.quality_score >= 82
    assert draft.engagement_score >= 70
    assert is_valid_trade_scenario(draft.trade_scenario)
    assert "$BTC" in draft.final_rendered_text
    assert "عمولة" not in draft.final_rendered_text
    assert draft.final_rendered_text.endswith(" ".join(draft.hashtags))
    assert saved == [draft]


@pytest.mark.asyncio
async def test_publisher_gate_requires_coin_tag_and_valid_levels():
    from app.square_publisher.service import SquarePublisherService, _sha

    now = datetime.now(UTC)
    scenario = make_scenario()
    scenario["event_id"] = "event-live"
    event_row = SimpleNamespace(
        status="accepted",
        payload=json.dumps({
            "event_time": now.isoformat(),
            "event_type": "VOLUME_EXPANSION",
            "metadata": {"volume_zscore": 3.2, "volume_usdt": 1000},
        }),
    )
    fact_row = SimpleNamespace(
        payload=json.dumps({"verification_status": "verified"})
    )
    review_row = SimpleNamespace(
        payload=json.dumps({
            "reviewer_user_id": 42,
            "metadata": {"reviewer_source": "human"},
        })
    )

    class Session:
        def __init__(self):
            self.scalar_calls = 0

        async def scalar(self, _query):
            self.scalar_calls += 1
            return event_row if self.scalar_calls == 1 else review_row

        async def scalars(self, _query):
            return SimpleNamespace(all=lambda: [fact_row])

    publisher = SquarePublisherService(SimpleNamespace())
    draft = SimpleNamespace(
        event_id="event-live",
        draft_id="draft-live",
        symbol="BTCUSDT",
        status="approved_for_publishing",
    )
    text = render_trade_scenario(scenario)
    data = {
        "generated_at": now.isoformat(),
        "final_rendered_text": text,
        "final_rendered_hash": _sha(text),
        "final_unicode_check": True,
        "factual_score": 100,
        "compliance_score": 100,
        "trade_scenario": scenario,
    }

    missing_coin_tag = dict(data, final_rendered_text="scenario text")
    missing_coin_tag["final_rendered_hash"] = _sha("scenario text")
    assert await publisher._eligibility_error(
        Session(), draft, missing_coin_tag
    ) == "coin_tag_missing"
    assert await publisher._eligibility_error(Session(), draft, data) is None


@pytest.mark.asyncio
async def test_liquidity_events_do_not_receive_directional_trade_scenarios():
    service = object.__new__(ContentWriterService)
    service.config = ContentWriterConfig()
    service.runtime = SimpleNamespace()
    event = SimpleNamespace(event_type=EventType.ORDER_BOOK_WALL)

    assert await service._trade_scenario(event) is None


@pytest.mark.asyncio
async def test_liquidity_event_publisher_gate_requires_a_human_reviewer():
    from app.square_publisher.service import SquarePublisherService, _sha

    now = datetime.now(UTC)
    event_row = SimpleNamespace(
        status="accepted",
        payload=json.dumps(
            {
                "event_time": now.isoformat(),
                "event_type": "ORDER_BOOK_WALL",
                "metadata": {
                    "wall_strength_zscore": 3.2,
                    "depth_imbalance": 0.1,
                    "volume_usdt": 1000,
                    "liquidity_data_live": True,
                },
            }
        ),
    )
    fact_row = SimpleNamespace(
        payload=json.dumps({"verification_status": "verified"})
    )
    review_row = SimpleNamespace(
        payload=json.dumps(
            {
                "reviewer_user_id": 0,
                "metadata": {"reviewer_source": "system_auto"},
            }
        )
    )

    class Session:
        def __init__(self):
            self.scalar_calls = 0

        async def scalar(self, _query):
            self.scalar_calls += 1
            return event_row if self.scalar_calls == 1 else review_row

        async def scalars(self, _query):
            return SimpleNamespace(all=lambda: [fact_row])

    publisher = SquarePublisherService(SimpleNamespace())
    draft = SimpleNamespace(
        event_id="event-wall",
        draft_id="draft-wall",
        symbol="BTCUSDT",
        status="approved_for_publishing",
    )
    text = "$BTC جدار أوامر تحت المراجعة اليدوية."
    data = {
        "generated_at": now.isoformat(),
        "final_rendered_text": text,
        "final_rendered_hash": _sha(text),
        "final_unicode_check": True,
        "factual_score": 100,
        "compliance_score": 100,
        "trade_scenario": None,
    }

    assert await publisher._eligibility_error(Session(), draft, data) == (
        "manual_review_required"
    )
