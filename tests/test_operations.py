import inspect
from collections import Counter
from types import SimpleNamespace

import pytest

from app.content_engine.writer.config import ContentWriterConfig
from app.operations import DEFAULTS, OperationsService, validate_setting
from app.storage.database import Database
from app.telegram_review.config import TelegramReviewConfig


def runtime(database):
    return SimpleNamespace(
        database=database,
        square_publisher=SimpleNamespace(enabled=False, max_age=300, credential_file=""),
        content_writer=SimpleNamespace(config=ContentWriterConfig()),
        telegram_review=SimpleNamespace(config=TelegramReviewConfig()),
    )


@pytest.mark.asyncio
async def test_runtime_settings_persist_and_apply_after_restart(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'runtime.db'}")
    await database.initialize()
    first_runtime = runtime(database)
    first = OperationsService(first_runtime)
    await first.initialize()
    await first.update({"publishing_mode": "PAUSED", "publisher_enabled": False}, "tester")
    second_runtime = runtime(database)
    second = OperationsService(second_runtime)
    await second.initialize()
    assert second.values["publishing_mode"] == "PAUSED"
    assert second_runtime.square_publisher.enabled is False
    assert second_runtime.content_writer.config.enabled is False
    assert (await second.audits())[0]["action"] == "runtime_settings_update"
    await database.close()


def test_runtime_settings_reject_secrets_and_invalid_ranges():
    with pytest.raises(ValueError, match="not_allowed"):
        validate_setting("square_api_key", "secret")
    with pytest.raises(ValueError, match="out_of_range"):
        validate_setting("maximum_network_retries", 99)


def test_runtime_settings_have_no_daily_limit():
    assert not any("daily" in key for key in DEFAULTS)


def test_runtime_modes_are_validated():
    assert validate_setting("publishing_mode", "AUTO") == "AUTO"
    assert validate_setting("publishing_mode", "MANUAL_REVIEW") == "MANUAL_REVIEW"
    assert validate_setting("publishing_mode", "PAUSED") == "PAUSED"
    with pytest.raises(ValueError, match="publishing_mode_invalid"):
        validate_setting("publishing_mode", "UNSAFE")


def test_liquidity_and_dominance_events_are_manual_review_only():
    for event_type in (
        "DOMINANCE_LEVEL_BREAK",
        "LIQUIDATION_BURST",
        "LIQUIDITY_VACUUM",
        "ORDER_BOOK_WALL",
        "LARGE_TRADE_CLUSTER",
        "CVD_PRICE_DIVERGENCE",
        "VOLUME_EXPANSION",
    ):
        assert OperationsService._requires_manual_review(event_type)
    assert not OperationsService._requires_manual_review("FUNDING_EXTREME")


@pytest.mark.asyncio
async def test_auto_worker_leaves_target_event_pending_for_human_review():
    class Repository:
        async def get(self, *args, **kwargs):
            return {"event_type": "ORDER_BOOK_WALL"}

    operations = object.__new__(OperationsService)
    operations.runtime = SimpleNamespace(
        content_writer=SimpleNamespace(repository=Repository()),
        content_events=SimpleNamespace(repository=Repository()),
    )
    operations.auto_skip_reasons = Counter()
    operations.auto_last_skip_reason = None
    review = SimpleNamespace(draft_id="draft-1", event_id="event-1")

    assert not await operations._decide_auto_review(review)
    assert operations.auto_skip_reasons["manual_review_required"] == 1


def test_auto_approval_filters_accepted_drafts_in_repository_query():
    source = inspect.getsource(OperationsService._auto_approve)
    assert 'status="accepted"' in source
    assert "ReviewStatus.PENDING" in source


def test_auto_gate_always_finalizes_rejected_reviews():
    source = inspect.getsource(OperationsService._decide_auto_review)
    assert "repository.decide" in source
    assert '"review_expired"' in source
    assert 'else "accepted"' in source


def test_auto_worker_recovers_from_storage_errors():
    source = inspect.getsource(OperationsService.run)
    assert "SQLAlchemyError" in source
    assert "auto_worker_failures" in source


def test_auto_priority_prefers_focused_actionable_symbols(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'priority.db'}")
    target = runtime(database)
    target.square_publisher._symbol_focus = lambda symbol: {
        "BTCUSDT": 98, "TRENDUSDT": 100
    }.get(symbol, 0)
    service = OperationsService(target)
    common = {"quality_score": 97, "similarity_score": .4,
              "generated_at": "2026-08-08T00:00:00+00:00"}
    trend = common | {"symbol": "TRENDUSDT", "event_type": "BREAKOUT_ATTEMPT"}
    random = common | {"symbol": "RANDOMUSDT", "event_type": "BREAKOUT_ATTEMPT"}
    assert service._auto_priority(trend) > service._auto_priority(random)


def test_auto_batch_selects_different_content_categories_first(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'diversity.db'}")
    target = runtime(database)
    service = OperationsService(target)
    drafts = [
        {"draft_id": "basis", "event_type": "BASIS_ANOMALY"},
        {"draft_id": "spot-futures", "event_type": "SPOT_FUTURES_DIVERGENCE"},
        {"draft_id": "wall", "event_type": "ORDER_BOOK_WALL"},
        {"draft_id": "whale", "event_type": "LARGE_TRADE_CLUSTER"},
        {"draft_id": "liquidation", "event_type": "LIQUIDATION_BURST"},
        {"draft_id": "report", "event_type": "MULTI_EVIDENCE_MARKET_EVENT"},
    ]
    chosen = service._diverse_auto_candidates(drafts, limit=5)
    assert [item["draft_id"] for item in chosen] == [
        "basis", "wall", "whale", "liquidation", "report"
    ]
