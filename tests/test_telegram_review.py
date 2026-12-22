import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.storage.database import ContentReviewRecord, Database
from app.telegram_review.authorization import AuthorizationGuard, SlidingWindowLimiter
from app.telegram_review.config import TelegramReviewConfig
from app.telegram_review.formatter import escape, split_message
from app.telegram_review.keyboards import callback, review_keyboard
from app.telegram_review.models import ContentReview, ReviewStatus
from app.telegram_review.repository import ReviewRepository
from app.telegram_review.service import TelegramReviewService, draft_version


def review(now=None):
    now = now or datetime.now(UTC)
    return ContentReview(
        review_id="review-1234567890abcdef",
        draft_id="draft-1",
        event_id="event-1",
        created_at=now,
        expires_at=now + timedelta(minutes=15),
        source_draft_generated_at=now,
        source_event_time=now,
        draft_version="version",
        writer_version="3.2.0",
        calculation_version="3.1",
        callback_nonce="abcdef1234567890",
        metadata={"event_score": 80, "confidence_score": 80, "conflicts": 0},
    )


def test_authorization_requires_user_and_chat_allowlists():
    guard = AuthorizationGuard({1}, {2})
    assert guard.authorized(1, 2)
    assert not guard.authorized(1, 3)
    assert not guard.authorized(9, 2)


def test_missing_token_or_allowlist_disables_polling():
    assert not TelegramReviewConfig(
        token="", allowed_user_ids=frozenset({1}), allowed_chat_ids=frozenset({2})
    ).active
    assert not TelegramReviewConfig(
        token="secret", allowed_user_ids=frozenset(), allowed_chat_ids=frozenset({2})
    ).active
    assert TelegramReviewConfig(
        token="secret", allowed_user_ids=frozenset({1}), allowed_chat_ids=frozenset({2})
    ).active


def test_callback_is_compact_and_has_no_publish_button():
    item = review()
    value = callback("a", item)
    assert len(value.encode()) <= 64
    labels = str(review_keyboard(item)).casefold()
    assert "نشر" not in labels and "publish" not in labels and "buy" not in labels


def test_message_splitting_and_html_escape():
    chunks = split_message("سطر\n" * 2000)
    assert len(chunks) > 1 and all(len(chunk) <= 3900 for chunk in chunks)
    assert escape("<token>&") == "&lt;token&gt;&amp;"


def test_rate_limiter_rejects_excess():
    limiter = SlidingWindowLimiter()
    assert limiter.allow("u", 2)
    assert limiter.allow("u", 2)
    assert not limiter.allow("u", 2)


@pytest.mark.asyncio
async def test_review_scan_limits_reads_to_fresh_accepted_drafts():
    service_under_test = service()
    draft_filters = []
    review_filters = []

    class ReviewRepositoryStub:
        async def expire_due(self):
            return 0

        async def pending_count(self):
            return 0

        async def list(self, **filters):
            review_filters.append(filters)
            return []

        async def expire_reviews(self, review_ids):
            return 0

    async def list_drafts(**filters):
        draft_filters.append(filters)
        return []

    service_under_test.repository = ReviewRepositoryStub()
    service_under_test.runtime.content_writer.repository.list = list_drafts
    service_under_test.runtime.content_events = SimpleNamespace(
        repository=SimpleNamespace()
    )
    service_under_test._lock = asyncio.Lock()
    service_under_test.limiter = SlidingWindowLimiter()
    service_under_test._recent_symbols = {}
    service_under_test._recent_types = {}
    service_under_test.metrics = {"expired_reviews": 0}

    await service_under_test.scan_queue()

    assert draft_filters[0]["status"] == "accepted"
    assert draft_filters[0]["limit"] == 50
    assert draft_filters[0]["generated_after"] is not None
    assert review_filters[0]["statuses"] == ["pending", "viewed", "deferred"]
    assert review_filters[0]["limit"] == service_under_test.config.maximum_pending_reviews


@pytest.mark.asyncio
async def test_expire_due_updates_only_one_bounded_batch(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'reviews.db'}")
    await database.initialize()
    now = datetime.now(UTC)
    async with database.sessions() as session:
        session.add_all(
            [
                ContentReviewRecord(
                    review_id=f"review-{index}",
                    short_id=f"short-{index}",
                    draft_id=f"draft-{index}",
                    event_id=f"event-{index}",
                    status="pending",
                    callback_nonce=f"nonce-{index}",
                    created_at=now - timedelta(hours=1),
                    expires_at=now - timedelta(minutes=30),
                    payload="{}",
                )
                for index in range(2)
            ]
        )
        await session.commit()

    repository = ReviewRepository(database)
    async with database.engine.connect() as connection:
        index_names = await connection.run_sync(
            lambda sync_connection: [
                row[1]
                for row in sync_connection.exec_driver_sql(
                    "PRAGMA index_list(content_reviews)"
                )
            ]
        )
    assert "ix_content_reviews_status_expiry_queue" in index_names
    async with database.engine.connect() as connection:
        plan = await connection.run_sync(
            lambda sync_connection: [
                row[3]
                for row in sync_connection.exec_driver_sql(
                    "EXPLAIN QUERY PLAN "
                    "SELECT review_id, draft_id, expires_at FROM content_reviews "
                    "WHERE status = 'pending' AND expires_at < '2026-01-01' "
                    "ORDER BY expires_at, review_id LIMIT 25"
                )
            ]
        )
    assert any("ix_content_reviews_status_expiry_queue" in item for item in plan)
    assert all("TEMP B-TREE" not in item for item in plan)
    assert await repository.expire_due(batch_size=1) == 1
    async with database.sessions() as session:
        statuses = list(
            (
                await session.scalars(
                    select(ContentReviewRecord.status).order_by(
                        ContentReviewRecord.review_id
                    )
                )
            ).all()
        )
    assert statuses == ["expired", "pending"]
    assert await repository.expire_due(batch_size=1) == 1
    await database.close()


class WriterRepo:
    async def facts(self, _):
        return [{"verification_status": "verified"}]

    async def quality(self, _):
        return {"factual_score": 100, "compliance_score": 100}


def service():
    runtime = SimpleNamespace(
        database=None,
        content_writer=SimpleNamespace(repository=WriterRepo()),
    )
    result = TelegramReviewService.__new__(TelegramReviewService)
    result.runtime = runtime
    result.config = TelegramReviewConfig()
    return result


def draft(now=None, status="accepted"):
    now = now or datetime.now(UTC)
    item = {
        "draft_id": "draft-1",
        "status": status,
        "generated_at": now.isoformat(),
        "full_text": "مسودة موثقة",
        "factual_score": 100,
        "compliance_score": 100,
    }
    return item


def event(now=None):
    now = now or datetime.now(UTC)
    return {
        "event_time": now.isoformat(),
        "event_score": 80,
        "confidence_score": 80,
        "conflicting_evidence_count": 0,
    }


@pytest.mark.asyncio
async def test_valid_approval_and_idempotency():
    now = datetime.now(UTC)
    item = draft(now)
    r = review(now)
    r.draft_version = draft_version(item)
    gate = await service().approval_gate(r, item, event(now))
    assert gate.accepted and gate.status == ReviewStatus.APPROVED
    r.review_status = ReviewStatus.APPROVED
    assert (await service().approval_gate(r, item, event(now))).idempotent


@pytest.mark.asyncio
async def test_stale_superseded_fact_and_compliance_failures():
    now = datetime.now(UTC)
    r = review(now)
    item = draft(now)
    r.draft_version = draft_version(item)
    stale = item | {"generated_at": (now - timedelta(minutes=10)).isoformat()}
    assert (await service().approval_gate(r, stale, event(now))).status == ReviewStatus.EXPIRED
    assert not (
        await service().approval_gate(r, item | {"status": "superseded"}, event(now))
    ).accepted
    bad = service()
    bad.runtime.content_writer.repository.facts = lambda _: None

    async def bad_facts(_):
        return [{"verification_status": "failed"}]

    bad.runtime.content_writer.repository.facts = bad_facts
    assert not (await bad.approval_gate(r, item, event(now))).accepted


@pytest.mark.asyncio
async def test_trade_scenario_requires_coin_tag_and_fresh_levels_for_approval():
    now = datetime.now(UTC)
    scenario = {
        "event_id": "event-1",
        "symbol": "BTCUSDT",
        "market": "futures",
        "direction": "bullish",
        "side": "شراء",
        "entry_trigger": 100.0,
        "stop_loss": 98.0,
        "take_profit_1": 103.0,
        "take_profit_2": 105.0,
        "entry_condition": "confirmed close over the level",
        "invalidation": "close under the stop",
        "source": "Binance closed one-minute candles",
        "source_candle_close_time": (now - timedelta(minutes=1)).isoformat(),
        "generated_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=5)).isoformat(),
    }
    item = draft(now) | {
        "symbol": "BTCUSDT",
        "market": "futures",
        "trade_scenario": scenario,
        "final_rendered_text": "سيناريو صفقة مقترح للمراجعة\nعلامة العملة القابلة للنقر: $BTC",
    }
    r = review(now)
    r.draft_version = draft_version(item)

    assert (await service().approval_gate(r, item, event(now))).accepted

    missing_coin_tag = item | {"final_rendered_text": ""}
    assert (
        await service().approval_gate(r, missing_coin_tag, event(now))
    ).status == ReviewStatus.INVALIDATED
    expired = scenario | {
        "expires_at": (now - timedelta(seconds=1)).isoformat()
    }
    assert (
        await service().approval_gate(
            r,
            item | {"trade_scenario": expired},
            event(now),
        )
    ).status == ReviewStatus.INVALIDATED


def test_no_forbidden_telegram_commands_or_routes_in_source():
    from pathlib import Path

    source = "\n".join(
        path.read_text(encoding="utf-8") for path in Path("app/telegram_review").glob("*.py")
    )
    for forbidden in ('"/publish"', '"/post"', '"/trade"', "publish-to-square"):
        assert forbidden not in source
