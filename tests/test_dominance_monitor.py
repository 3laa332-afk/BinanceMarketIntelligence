from datetime import UTC, datetime, timedelta

import pytest

from app.alerts.dominance_monitor import (
    DominanceMonitor,
    classify_market_regime,
    crossed_levels,
    parse_dominance,
)
from app.config import Settings
from app.content_engine.repository import ContentEventRepository
from app.content_engine.writer.config import ContentWriterConfig
from app.content_engine.writer.editorial import (
    ContentStrategist,
    EditorialEvidenceSelector,
)
from app.content_engine.writer.models import DraftStatus
from app.content_engine.writer.service import ContentWriterService
from app.square_publisher.renderer import render_final_post
from app.storage.database import Database


def test_parse_dominance_uses_global_cap_and_tether_cap():
    values = parse_dominance(
        {
            "data": {
                "total_market_cap": {"usd": 2_000_000_000_000},
                "market_cap_percentage": {"btc": 58.5},
                "market_cap_change_percentage_24h_usd": -1.25,
            }
        },
        [{"market_cap": 100_000_000_000}],
    )
    assert values == {
        "BTC.D": 58.5,
        "USDT.D": 5.0,
        "market_cap_change_24h_pct": -1.25,
    }


def test_crossed_levels_detects_each_direction_without_level_repeats():
    assert crossed_levels("BTC.D", 58.4, 60.1) == [
        ("up", 58.5),
        ("up", 60.0),
    ]
    assert crossed_levels("BTC.D", 56.6, 54.9) == [
        ("down", 56.5),
        ("down", 55.0),
    ]
    assert crossed_levels("USDT.D", 8.49, 8.51) == [("up", 8.5)]
    assert crossed_levels("USDT.D", 8.51, 8.49) == []
    assert crossed_levels("USDT.D", 7.51, 7.49) == [("down", 7.5)]


def test_market_regime_uses_dominance_and_global_market_cap_change():
    risk_off = classify_market_regime(
        {
            "BTC.D": 57.8,
            "USDT.D": 8.5,
            "market_cap_change_24h_pct": -1.2,
        }
    )
    risk_on = classify_market_regime(
        {
            "BTC.D": 57.4,
            "USDT.D": 8.1,
            "market_cap_change_24h_pct": 1.4,
        }
    )
    assert risk_off["key"] == "risk_off"
    assert risk_on["key"] == "risk_on"
    assert classify_market_regime({"BTC.D": 58.0, "USDT.D": 8.32})["key"] == "mixed"


@pytest.mark.asyncio
async def test_monitor_uses_levels_from_settings():
    monitor = DominanceMonitor(
        FakeRuntime(),
        Settings(_env_file=None, usdt_dominance_up_level_1=8.6),
    )
    try:
        assert monitor.levels["USDT.D"]["up"] == (8.6, 9.0)
    finally:
        await monitor.close()


class FakeEventRepository:
    def __init__(self):
        self.saved = []

    async def save(self, event, fingerprint):
        self.saved.append((event, fingerprint))
        return True


class FakeAlertManager:
    def __init__(self):
        self.events = []

    async def publish(self, event, data_fresh=True):
        self.events.append((event, data_fresh))
        return True


class FakeRuntime:
    def __init__(self):
        self.content_events = type(
            "ContentEvents",
            (),
            {"repository": FakeEventRepository()},
        )()
        self.alerts = FakeAlertManager()


@pytest.mark.asyncio
async def test_observe_publishes_only_real_crossings_as_alert_and_content_event():
    runtime = FakeRuntime()
    monitor = DominanceMonitor(runtime)
    start = datetime(2026, 12, 2, tzinfo=UTC)
    try:
        assert await monitor.observe(
            {
                "BTC.D": 58.4,
                "USDT.D": 8.49,
                "market_cap_change_24h_pct": 0.1,
            },
            start,
        ) == []
        crossings = await monitor.observe(
            {
                "BTC.D": 58.6,
                "USDT.D": 8.51,
                "market_cap_change_24h_pct": -1.2,
            },
            start + timedelta(seconds=30),
        )
        assert len(crossings) == 2
        assert len(runtime.alerts.events) == 2
        assert len(runtime.content_events.repository.saved) == 2

        event, _ = runtime.content_events.repository.saved[0]
        assert event.metadata["market_regime"] == "risk_off"
        assert event.metadata["market_cap_change_24h_pct"] == -1.2
        assert "فلتر المضاربة" in runtime.alerts.events[0][0].evidence
        selected, _ = EditorialEvidenceSelector().select(event)
        strategy = ContentStrategist().decide(event, selected, [])
        assert strategy.worthy
        assert event.event_type == "DOMINANCE_LEVEL_BREAK"

        text = render_final_post(
            {
                "headline": event.title_hint,
                "hook": event.summary_hint,
                "confidence_wording": "قراءة وصفية قابلة للتغير.",
                "closing": "تحتاج الحركة إلى تأكيد لاحق.",
                "hashtags": [],
            },
            [
                {"fact_type": item.evidence_type, "display_value": f"{item.value:.2f}%"}
                for item in event.evidence
            ],
        )
        assert "58.60%" in text
        assert "58.50%" in text
    finally:
        await monitor.close()


@pytest.mark.asyncio
async def test_long_data_gap_resets_baseline_instead_of_reporting_unobserved_crossing():
    runtime = FakeRuntime()
    monitor = DominanceMonitor(runtime)
    start = datetime(2026, 12, 2, tzinfo=UTC)
    try:
        await monitor.observe({"BTC.D": 58.4, "USDT.D": 8.0}, start)
        crossings = await monitor.observe(
            {"BTC.D": 60.1, "USDT.D": 8.0}, start + timedelta(minutes=4)
        )
        assert crossings == []
        assert runtime.alerts.events == []
    finally:
        await monitor.close()


@pytest.mark.asyncio
async def test_dominance_crossing_generates_a_fact_checked_square_draft(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'dominance.db'}")
    await database.initialize()
    now = datetime.now(UTC)
    runtime = FakeRuntime()
    monitor = DominanceMonitor(runtime)
    try:
        monitor.current_regime = classify_market_regime(
            {
                "BTC.D": 57.8,
                "USDT.D": 8.5,
                "market_cap_change_24h_pct": -1.2,
                "risk_framework": {
                    "partial_profit_pct": 2.5,
                    "full_profit_pct": 5.0,
                    "loss_limit_pct": -2.0,
                },
                "market_snapshot": {
                    "BTC.D": 57.8,
                    "USDT.D": 8.5,
                },
            }
        )
        event = monitor._content_event(
            "BTC.D",
            "up",
            58.5,
            58.4,
            58.6,
            now,
            -1.2,
            {"BTC.D": 57.8, "USDT.D": 8.5, "risk_framework": {
                "partial_profit_pct": 2.5,
                "full_profit_pct": 5.0,
                "loss_limit_pct": -2.0,
            }},
        )
        repository = ContentEventRepository(database)
        await repository.save(event, "dominance-test")
        runtime = type(
            "WriterRuntime",
            (),
            {
                "database": database,
                "content_events": type("Events", (), {"repository": repository})(),
            },
        )()
        draft = await ContentWriterService(
            runtime, ContentWriterConfig()
        ).generate(event.event_id, request_source="test")
        assert draft.status == DraftStatus.ACCEPTED, draft.rejection_reasons
        assert "58.50%" in draft.final_rendered_text
        assert "58.60%" in draft.final_rendered_text
        assert "فلتر السيولة العام:" in draft.final_rendered_text
        assert "ضغط سيولة / تحوّط" in draft.final_rendered_text
        assert "BTC.D 57.80%" in draft.final_rendered_text
        assert "USDT.D 8.50%" in draft.final_rendered_text
        assert "+2.5%" in draft.final_rendered_text
        assert "+5%" in draft.final_rendered_text
        assert "-2%" in draft.final_rendered_text
    finally:
        await monitor.close()
        await database.close()
