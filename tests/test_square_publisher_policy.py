import inspect
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.square_publisher.service import (
    DAILY_POST_LIMIT,
    PLATFORM_RESTRICTION_COOLDOWN,
    PUBLISH_INTERVAL_SECONDS,
    SquarePublisherService,
    _normalized_text,
    _sha,
)
from app.storage.database import (
    ContentDraftRecord,
    ContentEventRecord,
    ContentPublishAnalyticsRecord,
    ContentPublishRecord,
    ContentReviewRecord,
    Database,
)


@pytest.fixture
async def publisher(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'publisher.db'}")
    await database.initialize()
    service = SquarePublisherService(
        SimpleNamespace(database=database, running=True), enabled=False
    )
    yield service
    await database.close()


def identity(suffix: str) -> dict:
    return {
        "final_rendered_hash": _sha(f"text-{suffix}"),
        "normalized_text_hash": _sha(f"normalized-{suffix}"),
        "event_fingerprint": _sha(f"event-fingerprint-{suffix}"),
        "editorial_fingerprint": _sha(f"editorial-{suffix}"),
    }


async def add_published(
    session, index: int, *, symbol="BTCUSDT", values=None, published_at=None
):
    values = values or identity(str(index))
    published_at = published_at or datetime.now(UTC)
    session.add(
        ContentPublishRecord(
            publish_id=f"publish-{index}",
            draft_id=f"draft-{index}",
            event_id=f"event-{index}",
            status="published",
            attempts=1,
            created_at=published_at,
            published_at=published_at,
            payload=json.dumps({"symbol": symbol, **values}),
        )
    )


@pytest.mark.asyncio
async def test_ten_distinct_posts_are_not_blocked_by_a_daily_count(publisher):
    async with publisher.runtime.database.sessions() as session:
        for index in range(10):
            await add_published(session, index)
        await session.commit()
        target = SimpleNamespace(draft_id="target", event_id="event-target", symbol="ETHUSDT")
        assert await publisher._duplicate_error(session, target, identity("target")) is None


@pytest.mark.asyncio
async def test_scheduler_spaces_posts_across_the_day(publisher):
    now = datetime.now(UTC)
    async with publisher.runtime.database.sessions() as session:
        await add_published(session, 1, published_at=now - timedelta(seconds=30))
        await session.commit()
        gate = await publisher._publishing_gate(session, now)
    assert gate["reason"] == "pacing"
    assert (gate["next_publish_at"] - now).total_seconds() == pytest.approx(
        PUBLISH_INTERVAL_SECONDS - 30
    )


@pytest.mark.asyncio
async def test_global_cooldown_rejects_posts_sixteen_minutes_apart(publisher):
    now = datetime.now(UTC)
    async with publisher.runtime.database.sessions() as session:
        await add_published(session, 801, published_at=now - timedelta(minutes=16))
        await session.commit()
        gate = await publisher._publishing_gate(session, now)
    assert gate["reason"] == "pacing"
    assert (gate["next_publish_at"] - now).total_seconds() == pytest.approx(
        164 * 60
    )


@pytest.mark.asyncio
async def test_scheduler_stops_at_platform_daily_limit(publisher):
    now = datetime.now(UTC).replace(hour=12)
    async with publisher.runtime.database.sessions() as session:
        for index in range(DAILY_POST_LIMIT):
            await add_published(
                session, index, published_at=now - timedelta(minutes=index)
            )
        await session.commit()
        gate = await publisher._publishing_gate(session, now)
    assert gate["reason"] == "daily_limit_reached"
    assert gate["published_today"] == DAILY_POST_LIMIT
    assert gate["next_publish_at"].date() == (now + timedelta(days=1)).date()


@pytest.mark.asyncio
async def test_health_reports_active_growth_pacing_settings(publisher):
    status = await publisher.status()
    assert status["global_cooldown_minutes"] == 180
    assert status["symbol_cooldown_minutes"] == 360
    assert status["daily_post_limit"] == 6
    assert status["published_today"] == 0


@pytest.mark.asyncio
async def test_health_reads_persisted_daily_count_and_pacing_reason(publisher):
    async with publisher.runtime.database.sessions() as session:
        await add_published(
            session, 802, published_at=datetime.now(UTC) - timedelta(minutes=16)
        )
        await session.commit()
    status = await publisher.status()
    assert status["published_today"] == 1
    assert status["scheduler_state"] == "pacing"
    assert status["next_publish_at"] is not None


@pytest.mark.asyncio
async def test_health_uses_database_verified_snapshot_without_rescanning(publisher):
    publisher._pacing_status_refreshed = True
    publisher.metrics["published_today"] = 4
    publisher.metrics["scheduler_state"] = "pacing"
    publisher.metrics["next_publish_at"] = "2026-12-03T00:28:00+00:00"

    def unexpected_database_scan():
        raise AssertionError("health should use the current gate snapshot")

    publisher.runtime.database.sessions = unexpected_database_scan
    status = await publisher.status()

    assert status["published_today"] == 4
    assert status["scheduler_state"] == "pacing"
    assert status["next_publish_at"] == "2026-12-03T00:28:00+00:00"
    assert status["status_details_stale"] is False


@pytest.mark.parametrize(
    ("symbol", "excluded"),
    [
        ("USDCUSDT", True),
        ("FDUSDUSDT", True),
        ("BTCUSDC", False),
        ("XAUTUSDT", False),
    ],
)
@pytest.mark.asyncio
async def test_publisher_stablecoin_policy_matches_base_asset(symbol, excluded, publisher):
    assert publisher._is_excluded_stablecoin(symbol) is excluded


@pytest.mark.asyncio
async def test_symbol_cooldown_is_longer_than_global_cooldown(publisher):
    now = datetime.now(UTC)
    published_at = now - timedelta(hours=4)
    async with publisher.runtime.database.sessions() as session:
        await add_published(session, 77, symbol="BTCUSDT", published_at=published_at)
        session.add(ContentDraftRecord(
            draft_id="draft-77", event_id="event-77", symbol="BTCUSDT",
            selected_style="PROFESSIONAL_ANALYTICAL", status="published",
            preferred=1, writer_version="test", calculation_version="test",
            generated_at=published_at, payload="{}",
        ))
        await session.commit()
        gate = await publisher._publishing_gate(session, now, symbol="BTCUSDT")
    assert gate["reason"] == "symbol_cooldown"
    assert gate["next_publish_at"] == published_at + timedelta(hours=6)


@pytest.mark.asyncio
async def test_manual_analytics_upserts_one_snapshot_for_published_post(publisher):
    now = datetime.now(UTC)
    async with publisher.runtime.database.sessions() as session:
        await add_published(session, 901, published_at=now)
        await session.commit()

    first = await publisher.record_analytics(
        "publish-901", views=120, likes=8, comments=2, shares=1,
        collected_at=now,
    )
    later = await publisher.record_analytics(
        "publish-901", views=350, likes=21, comments=4, shares=3,
        collected_at=now + timedelta(hours=1),
    )
    rows = await publisher.list(limit=10)
    item = next(row for row in rows if row["publish_id"] == "publish-901")

    assert first["views"] == 120
    assert later["views"] == 350
    assert item["analytics"]["likes"] == 21
    async with publisher.runtime.database.sessions() as session:
        count = await session.scalar(
            select(ContentPublishAnalyticsRecord.id).where(
                ContentPublishAnalyticsRecord.publish_id == "publish-901"
            )
        )
        rows_count = await session.scalar(
            select(func.count()).select_from(ContentPublishAnalyticsRecord)
        )
    assert count is not None
    assert rows_count == 1


@pytest.mark.asyncio
async def test_manual_analytics_requires_published_record(publisher):
    async with publisher.runtime.database.sessions() as session:
        session.add(
            ContentPublishRecord(
                publish_id="pending-analytics", draft_id="draft-pending",
                event_id="event-pending", status="pending_publish", attempts=0,
                created_at=datetime.now(UTC), payload="{}",
            )
        )
        await session.commit()
    with pytest.raises(ValueError, match="analytics_requires_published_post"):
        await publisher.record_analytics(
            "pending-analytics", views=2, likes=None, comments=None, shares=None,
            collected_at=datetime.now(UTC),
        )


@pytest.mark.asyncio
async def test_platform_220009_pauses_until_next_utc_day(publisher):
    now = datetime.now(UTC).replace(hour=12)
    async with publisher.runtime.database.sessions() as session:
        session.add(ContentPublishRecord(
            publish_id="publish-limit", draft_id="draft-limit",
            event_id="event-limit", status="publish_failed", attempts=1,
            safe_error="platform_error_220009", created_at=now, payload="{}",
        ))
        await session.commit()
        gate = await publisher._publishing_gate(session, now)
    assert gate["reason"] == "daily_limit_reached"


@pytest.mark.asyncio
async def test_platform_30023_opens_a_72_hour_circuit_breaker(publisher):
    now = datetime.now(UTC)
    restricted_at = now - timedelta(hours=2)
    async with publisher.runtime.database.sessions() as session:
        session.add(ContentPublishRecord(
            publish_id="publish-restricted", draft_id="draft-restricted",
            event_id="event-restricted", status="publish_failed", attempts=1,
            safe_error="platform_error_30023", created_at=restricted_at, payload="{}",
        ))
        await session.commit()
        gate = await publisher._publishing_gate(session, now)
    assert gate["reason"] == "platform_restricted"
    assert gate["next_publish_at"] == restricted_at + PLATFORM_RESTRICTION_COOLDOWN


@pytest.mark.asyncio
async def test_repeated_30023_does_not_extend_restriction_window(publisher):
    now = datetime.now(UTC)
    first_rejection = now - timedelta(hours=73)
    async with publisher.runtime.database.sessions() as session:
        for index, created_at in enumerate(
            (first_rejection, now - timedelta(minutes=5)), start=1
        ):
            session.add(ContentPublishRecord(
                publish_id=f"publish-restriction-{index}",
                draft_id=f"draft-restriction-{index}",
                event_id=f"event-restriction-{index}", status="publish_failed",
                attempts=1, safe_error="platform_error_30023",
                created_at=created_at, payload="{}",
            ))
        await session.commit()
        gate = await publisher._publishing_gate(session, now)
    assert gate["reason"] is None


def test_professional_priority_prefers_quality_and_readability():
    generated_at = datetime.now(UTC)
    polished = SimpleNamespace(
        payload=json.dumps({"quality_score": 98, "readability_score": 95,
                            "engagement_score": 90, "similarity_score": .3,
                            "selected_style": "PROFESSIONAL_ANALYTICAL"}),
        selected_style="PROFESSIONAL_ANALYTICAL", generated_at=generated_at,
    )
    weaker = SimpleNamespace(
        payload=json.dumps({"quality_score": 90, "readability_score": 99,
                            "engagement_score": 99, "similarity_score": .1,
                            "selected_style": "PROFESSIONAL_ANALYTICAL"}),
        selected_style="PROFESSIONAL_ANALYTICAL", generated_at=generated_at,
    )
    assert (SquarePublisherService._professional_priority(polished)
            > SquarePublisherService._professional_priority(weaker))


def test_publisher_requires_qualified_growth_signals():
    volume = SimpleNamespace(payload=json.dumps({
        "event_type": "VOLUME_EXPANSION",
        "metadata": {"growth_signal": {"volume_zscore": 3, "volume_usdt": 100}},
    }))
    weak_volume = SimpleNamespace(payload=json.dumps({
        "event_type": "VOLUME_EXPANSION",
        "metadata": {"growth_signal": {"volume_zscore": 2.99, "volume_usdt": 100}},
    }))
    weak_wall = SimpleNamespace(payload=json.dumps({
        "event_type": "ORDER_BOOK_WALL",
        "metadata": {"growth_signal": {
            "wall_strength_zscore": 4,
            "depth_imbalance": 0.1,
            "volume_usdt": 100,
            "liquidity_data_live": False,
        }},
    }))

    assert SquarePublisherService._qualifies_draft(volume)
    assert not SquarePublisherService._qualifies_draft(weak_volume)
    assert not SquarePublisherService._qualifies_draft(weak_wall)


def test_professional_priority_prefers_actionable_trade_events():
    generated_at = datetime.now(UTC)
    liquidation = SimpleNamespace(
        payload=json.dumps({"event_type": "LIQUIDATION_BURST", "quality_score": 96,
                            "readability_score": 95, "engagement_score": 90,
                            "similarity_score": .3}),
        selected_style="PROFESSIONAL_ANALYTICAL", generated_at=generated_at,
    )
    funding = SimpleNamespace(
        payload=json.dumps({"event_type": "FUNDING_EXTREME", "quality_score": 99,
                            "readability_score": 99, "engagement_score": 99,
                            "similarity_score": .1}),
        selected_style="PROFESSIONAL_ANALYTICAL", generated_at=generated_at,
    )
    assert (SquarePublisherService._professional_priority(liquidation)
            > SquarePublisherService._professional_priority(funding))


def test_professional_priority_prefers_deep_intelligence_over_raw_trend_stats():
    generated_at = datetime.now(UTC)
    deep = SimpleNamespace(
        payload=json.dumps({
            "event_type": "OPEN_INTEREST_FLUSH", "quality_score": 95,
            "opening_source_context": {"selected_evidence": [
                "open_interest_change", "liquidations", "basis", "price"
            ]},
        }),
        selected_style="URGENT_BRIEF", generated_at=generated_at,
    )
    shallow_trend = SimpleNamespace(
        payload=json.dumps({
            "event_type": "TREND_MARKET_READING", "quality_score": 99,
            "opening_source_context": {"selected_evidence": [
                "price_change_24h", "quote_volume_24h", "price", "spread"
            ]},
        }),
        selected_style="PROFESSIONAL_ANALYTICAL", generated_at=generated_at,
    )
    assert (SquarePublisherService._professional_priority(deep)
            > SquarePublisherService._professional_priority(shallow_trend))


def test_content_categories_cover_requested_editorial_mix():
    publisher = SquarePublisherService
    assert publisher._content_category("ORDER_BOOK_WALL") == "order_flow"
    assert publisher._content_category("LARGE_TRADE_CLUSTER") == "whales"
    assert publisher._content_category("LIQUIDATION_BURST") == "liquidations"
    assert publisher._content_category("MULTI_EVIDENCE_MARKET_EVENT") == "coin_report"
    assert publisher._content_category("SPOT_FUTURES_DIVERGENCE") == "cross_market"


@pytest.mark.asyncio
async def test_symbol_focus_prioritizes_majors_and_live_trends(publisher):
    publisher.runtime.rankings = {
        "spot": [{"symbol": "TRENDUSDT", "rank": 1}],
        "futures": [{"symbol": "OTHERUSDT", "rank": 1}],
    }
    assert publisher._symbol_focus("TRENDUSDT") == 100
    assert publisher._symbol_focus("BTCUSDT") == 98
    assert publisher._symbol_focus("RANDOMUSDT") == 0
    assert publisher._trend_rank("TRENDUSDT") == 1
    assert publisher._trend_rank("BTCUSDT") is None
    assert publisher._trend_bonus(1) > publisher._trend_bonus(20) > 0
    assert publisher._trend_bonus(21) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target_update", "identity_update", "reason"),
    [
        ({"draft_id": "draft-1"}, {}, "duplicate_draft"),
        ({"event_id": "event-1"}, {}, "duplicate_event"),
        ({}, {"final_rendered_hash": identity("1")["final_rendered_hash"]},
         "duplicate_final_hash"),
        ({}, {"event_fingerprint": identity("1")["event_fingerprint"]},
         "duplicate_event_fingerprint"),
    ],
)
async def test_persistent_duplicate_identities_are_rejected(
    publisher, target_update, identity_update, reason
):
    async with publisher.runtime.database.sessions() as session:
        await add_published(session, 1)
        await session.commit()
        target = SimpleNamespace(draft_id="target", event_id="event-target", symbol="BTCUSDT")
        for key, value in target_update.items():
            setattr(target, key, value)
        values = identity("target") | identity_update
        assert await publisher._duplicate_error(session, target, values) == reason


@pytest.mark.asyncio
async def test_same_symbol_with_materially_different_event_is_allowed(publisher):
    async with publisher.runtime.database.sessions() as session:
        await add_published(session, 1, symbol="BTCUSDT")
        await session.commit()
        target = SimpleNamespace(draft_id="target", event_id="new-event", symbol="BTCUSDT")
        assert await publisher._duplicate_error(session, target, identity("different")) is None


def test_normalized_wording_hash_catches_whitespace_and_unicode_variants():
    left = _sha(_normalized_text("BTC\u00a0 يتحرك"))
    right = _sha(_normalized_text("BTC   يتحرك"))
    assert left == right


def test_publisher_loop_continues_after_each_candidate():
    source = inspect.getsource(SquarePublisherService.run)
    assert "while self.runtime.running" in source
    assert "break" not in source


@pytest.mark.asyncio
async def test_restart_recovery_cancels_stale_and_retries_fresh(publisher):
    now = datetime.now(UTC)
    async with publisher.runtime.database.sessions() as session:
        for suffix, age, status in (
            ("stale-recovery", 600, "pending_publish"),
            ("fresh-recovery", 10, "publishing"),
        ):
            created = now - timedelta(seconds=age)
            session.add(ContentDraftRecord(
                draft_id=f"draft-{suffix}", event_id=f"event-{suffix}",
                symbol="BTCUSDT", selected_style="PROFESSIONAL_ANALYTICAL",
                status="approved_for_publishing", preferred=1, writer_version="test",
                calculation_version="test", generated_at=created, payload="{}",
            ))
            session.add(ContentPublishRecord(
                publish_id=f"publish-{suffix}", draft_id=f"draft-{suffix}",
                event_id=f"event-{suffix}", status=status, attempts=0,
                created_at=created, payload="{}",
            ))
        await session.commit()
    await publisher._recover_queue_after_restart(now)
    async with publisher.runtime.database.sessions() as session:
        rows = {
            row.draft_id: row
            for row in (await session.scalars(select(ContentPublishRecord))).all()
        }
    assert rows["draft-stale-recovery"].status == "cancelled"
    assert rows["draft-stale-recovery"].safe_error == "stale_draft"
    assert rows["draft-fresh-recovery"].status == "retry_scheduled"
    assert rows["draft-fresh-recovery"].safe_error == "recovered_after_restart"


@pytest.mark.asyncio
async def test_candidate_query_skips_stale_and_terminal_rows_without_starvation(publisher):
    now = datetime.now(UTC)
    async with publisher.runtime.database.sessions() as session:
        for suffix, age_seconds in (("stale", 600), ("terminal", 10), ("fresh", 5)):
            created = now - timedelta(seconds=age_seconds)
            session.add(ContentEventRecord(
                event_id=f"event-{suffix}", symbol="BTCUSDT", market="futures",
                event_type="VOLUME_EXPANSION", direction="up", status="accepted", event_score=90,
                detected_at=created, event_time=created, calculation_version="test",
                fingerprint=f"fingerprint-{suffix}", payload="{}",
            ))
            session.add(ContentDraftRecord(
                draft_id=f"draft-{suffix}", event_id=f"event-{suffix}",
                symbol="BTCUSDT", selected_style="analytical",
                status="approved_for_publishing", preferred=1, writer_version="test",
                calculation_version="test", generated_at=created, payload="{}",
            ))
            session.add(ContentReviewRecord(
                review_id=f"review-{suffix}", short_id=f"r-{suffix}",
                draft_id=f"draft-{suffix}", event_id=f"event-{suffix}",
                status="approved", callback_nonce=f"nonce-{suffix}", created_at=created,
                expires_at=now + timedelta(minutes=5), payload="{}",
            ))
        session.add(ContentPublishRecord(
            publish_id="publish-terminal", draft_id="draft-terminal",
            event_id="event-terminal", status="cancelled", attempts=0,
            safe_error="stale_draft", created_at=now, payload="{}",
        ))
        await session.commit()
        rows = (await session.scalars(publisher._candidate_query(now))).all()
    assert [row.draft_id for row in rows] == ["draft-fresh"]
