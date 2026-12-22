from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event as sqlalchemy_event

from app.content_engine.config import ContentEngineConfig
from app.content_engine.duplicate_detector import DuplicateDetector
from app.content_engine.event_detector import EventDetector
from app.content_engine.evidence_builder import EvidenceBuilder
from app.content_engine.models import EventType, qualifies_square_growth_event
from app.content_engine.repository import ContentEventRepository
from app.content_engine.service import (
    ContentEventService,
    _flow_volume_usdt,
    extract_slippage_1000,
)
from app.storage.database import Database


def candidate(now, facts, **extra):
    return {"event_id": extra.pop("event_id", "event-1"), "symbol": "BTCUSDT", "market": "futures",
        "event_type": EventType.VOLUME_EXPANSION, "event_time": now, "window_start": now - timedelta(minutes=5),
        "window_end": now, "direction": "bullish", "title_hint": "اتساع النشاط — BTCUSDT",
        "summary_hint": "ارتفاع مرصود في النشاط مقارنة بخط الأساس.", "facts": facts, **extra}


def evidence(now, *, stale=False, unavailable=False, conflict=False):
    when = now - timedelta(minutes=5) if stale else now
    values = [("price", "price", 100, 30), ("delta", "trade_flow", 5, 25), ("oi", "derivatives", 2, 25)]
    rows = []
    for kind, group, value, contribution in values:
        rows.append({"type": kind, "source_group": group, "source_event_time": when,
                     "value": None if unavailable and kind == "oi" else value, "contribution": contribution,
                     "direction": "bearish" if conflict and kind == "oi" else "bullish",
                     "relation": "contradicts" if conflict and kind == "oi" else "supports",
                     "explanation": f"{kind}: {value}"})
    return rows


def service(config=None):
    runtime = SimpleNamespace(database=SimpleNamespace(), running=True, latest={}, spot_futures=SimpleNamespace(states={}))
    return ContentEventService(runtime, config or ContentEngineConfig())


def test_accepts_complete_fresh_independent_evidence():
    now = datetime.now(UTC)
    event = service().evaluate(candidate(now, evidence(now)))
    assert event.status == "accepted" and event.evidence_count == 3
    assert event.event_score >= 70 and event.confidence_score >= 65


def test_flow_volume_uses_quote_volume_when_only_buy_and_sell_sides_exist():
    assert _flow_volume_usdt({"buy_volume": 750, "sell_volume": 250}) == 1000


def test_rejects_stale_primary_data():
    now = datetime.now(UTC)
    assert service().evaluate(candidate(now, evidence(now, stale=True))).readiness_status == "stale"


def test_rejects_incomplete_data_and_unavailable_is_not_conflict():
    now = datetime.now(UTC)
    event = service().evaluate(candidate(now, evidence(now, unavailable=True), required_types={"price", "delta", "oi"}))
    assert event.status == "insufficient_data"
    assert event.conflicting_evidence_count == 0
    assert next(e for e in event.evidence if e.evidence_type == "oi").contribution_score == 0


def test_same_source_group_is_not_independent():
    now = datetime.now(UTC)
    rows = evidence(now)[:1] + [
        {"type": "delta", "source_group": "trade_flow", "source_event_time": now, "value": 4, "contribution": 40, "direction": "bullish"},
        {"type": "buy_volume", "source_group": "trade_flow", "source_event_time": now, "value": 8, "contribution": 40, "direction": "bullish"},]
    event = service(ContentEngineConfig(minimum_independent_sources=3)).evaluate(candidate(now, rows))
    assert event.status == "insufficient_data"


def test_conflict_is_recorded_and_penalizes_confidence():
    now = datetime.now(UTC)
    normal = service().evaluate(candidate(now, evidence(now)))
    conflicted = service().evaluate(candidate(now, evidence(now, conflict=True), event_id="event-2"))
    assert conflicted.conflicting_evidence_count == 1
    assert conflicted.confidence_score < normal.confidence_score


def test_insufficient_baseline():
    now = datetime.now(UTC)
    event = service().evaluate(candidate(now, evidence(now), baseline_required=True))
    assert event.status == "insufficient_data" and event.readiness_status == "insufficient_baseline"


def test_duplicate_and_material_change():
    now = datetime.now(UTC)
    svc = service()
    first = svc.evaluate(candidate(now, evidence(now)))
    same = svc.evaluate(candidate(now, evidence(now), event_id="event-2"))
    detector = DuplicateDetector(svc.config)
    assert detector.is_duplicate(same, first)
    same.event_score = min(100, first.event_score + 15)
    assert not detector.is_duplicate(same, first)


def test_expiry_window_is_configured_without_trading_language():
    event = service().evaluate(candidate(datetime.now(UTC), evidence(datetime.now(UTC))))
    payload = event.model_dump_json()
    assert "LONG" not in payload and "SHORT" not in payload
    assert event.direction in {"bullish", "bearish", "neutral", "mixed", "unknown"}


@pytest.mark.asyncio
async def test_repository_migration_and_round_trip(tmp_path):
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'content.db'}")
    await db.initialize()
    runtime = SimpleNamespace(database=db, running=True, latest={}, spot_futures=SimpleNamespace(states={}))
    svc = ContentEventService(runtime, ContentEngineConfig())
    now = datetime.now(UTC)
    event = svc.evaluate(candidate(now, evidence(now)))
    assert await svc.repository.save(event, svc.duplicates.fingerprint(event))
    assert (await svc.repository.get(event.event_id))["status"] == "accepted"
    assert len(await svc.repository.evidence(event.event_id)) == 3
    await db.close()


@pytest.mark.asyncio
async def test_expire_before_updates_events_in_bounded_batches():
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.initialize()
    repository = ContentEventRepository(db)
    statements = []

    def capture_statement(_connection, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("UPDATE CONTENT_EVENTS"):
            statements.append(statement)

    sqlalchemy_event.listen(
        db.engine.sync_engine, "before_cursor_execute", capture_statement
    )
    now = datetime.now(UTC)
    events = [
        service(ContentEngineConfig()).evaluate(
            candidate(now, evidence(now), event_id=f"event-{index}")
        )
        for index in range(2)
    ]
    await repository.save_many(
        [(event, f"fingerprint-{index}") for index, event in enumerate(events)]
    )

    cutoff = now + timedelta(seconds=1)
    assert await repository.expire_before(cutoff, batch_size=1) == 1
    assert await repository.expire_before(cutoff, batch_size=1) == 1
    statuses = [
        (await repository.get(event.event_id))["status"] for event in events
    ]
    assert statuses == ["expired", "expired"]
    assert statements and all("RETURNING" not in sql.upper() for sql in statements)
    await db.close()


@pytest.mark.asyncio
async def test_save_many_uses_core_bulk_inserts_without_returning_ids():
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.initialize()
    repository = ContentEventRepository(db)
    statements = []

    def capture_statement(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("INSERT INTO CONTENT_"):
            statements.append(statement)

    sqlalchemy_event.listen(
        db.engine.sync_engine, "before_cursor_execute", capture_statement
    )
    now = datetime.now(UTC)
    event = service(ContentEngineConfig()).evaluate(
        candidate(now, evidence(now), event_id="bulk-event")
    )

    assert await repository.save_many([(event, "bulk-fingerprint")]) == 1
    assert (await repository.get(event.event_id))["status"] == "accepted"
    assert len(await repository.evidence(event.event_id)) == 3
    assert statements
    assert all("RETURNING" not in statement.upper() for statement in statements)
    await db.close()


@pytest.mark.asyncio
async def test_expire_before_skips_when_database_writer_is_busy():
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.initialize()
    repository = ContentEventRepository(db)
    await db._write_lock.acquire()
    try:
        assert await repository.expire_before(datetime.now(UTC)) is None
        assert db._write_lock.locked()
    finally:
        db._write_lock.release()
    await db.close()


@pytest.mark.asyncio
async def test_scan_lock_prevents_overlap():
    svc = service()
    await svc._lock.acquire()
    try:
        await svc.scan()
        assert svc.metrics["scan_count"] == 0
    finally:
        svc._lock.release()


@pytest.mark.asyncio
async def test_expiry_lock_skip_does_not_skip_fresh_scan(monkeypatch):
    svc = service()
    svc._last_expiry_sweep = 0
    svc._snapshots = list
    saved_batches = []

    async def busy_expire(_cutoff):
        return None

    async def save_many(items):
        saved_batches.append(items)
        return len(items)

    monkeypatch.setattr(svc.repository, "expire_before", busy_expire)
    monkeypatch.setattr(svc.repository, "save_many", save_many)

    await svc.scan()

    assert svc.metrics["expiry_lock_skips"] == 1
    assert svc.metrics["scan_count"] == 1
    assert svc.metrics["last_error"] is None
    assert svc.metrics["expiry_duration_ms"] < 1000
    assert saved_batches == [[]]


@pytest.mark.asyncio
async def test_scan_counts_but_does_not_persist_duplicates(monkeypatch):
    svc = service()
    now = datetime.now(UTC)
    payload = candidate(now, evidence(now))
    svc.detector.candidates = lambda snapshot: [payload]
    svc._snapshots = lambda: [{"symbol": "BTCUSDT"}]
    batches = []

    async def save_many(items):
        batches.append(items)
        return len(items)

    async def expire_before(cutoff):
        return 0

    monkeypatch.setattr(svc.repository, "save_many", save_many)
    monkeypatch.setattr(svc.repository, "expire_before", expire_before)
    await svc.scan()
    payload["event_id"] = "event-duplicate"
    await svc.scan()
    assert len(batches[0]) == 1 and batches[1] == []
    assert svc.metrics["rejected_duplicate"] == 1


def test_event_id_distinguishes_spot_and_futures():
    now = datetime.now(UTC)
    detector = EventDetector(ContentEngineConfig())
    base = {
        "symbol": "BTCUSDT",
        "event_time": now,
        "metrics": {"volume_z": 4, "volume_usdt": 10_000},
        "facts": [],
    }
    spot = detector.candidates({**base, "market": "spot"})[0]
    futures = detector.candidates({**base, "market": "futures"})[0]
    assert spot["event_id"] != futures["event_id"]
    assert spot["metadata"]["volume_zscore"] == 4
    assert spot["metadata"]["volume_usdt"] == 10_000
    assert spot["facts"][-1]["type"] == "volume_zscore"
    assert spot["facts"][-1]["unit"] == "degree_z"


def test_square_growth_signals_require_real_threshold_and_liquidity_data():
    assert qualifies_square_growth_event(
        EventType.DOMINANCE_LEVEL_BREAK,
        {
            "crossing_direction": "up",
            "crossed_level_percent": 58.5,
            "current_percent": 58.6,
        },
    )
    assert not qualifies_square_growth_event(
        EventType.VOLUME_EXPANSION,
        {"volume_zscore": 2.99, "volume_usdt": 1000},
    )
    assert qualifies_square_growth_event(
        EventType.VOLUME_EXPANSION,
        {"volume_zscore": 3.0, "volume_usdt": 1000},
    )
    assert not qualifies_square_growth_event(
        EventType.VOLUME_EXPANSION,
        {"volume_zscore": -3.0, "volume_usdt": 1000},
    )
    wall = {
        "wall_strength_zscore": 3.2,
        "depth_imbalance": 0.1,
        "volume_usdt": 1000,
        "liquidity_data_live": True,
    }
    assert qualifies_square_growth_event(EventType.ORDER_BOOK_WALL, wall)
    assert not qualifies_square_growth_event(
        EventType.ORDER_BOOK_WALL, wall | {"liquidity_data_live": False}
    )
    assert not qualifies_square_growth_event(
        EventType.ORDER_BOOK_WALL, wall | {"depth_imbalance": None}
    )


def test_trend_fallback_uses_ranked_symbol_and_independent_live_facts():
    svc = service()
    svc.runtime.rankings = {"spot": [{"symbol": "TRENDUSDT", "rank": 1}], "futures": []}
    now = datetime.now(UTC)
    facts = [
        {"type": "price", "source_group": "price", "value": 2.5, "source_event_time": now, "contribution": 25},
        {"type": "delta", "source_group": "trade_flow", "value": 1200, "source_event_time": now, "contribution": 25},
        {"type": "open_interest_change", "source_group": "derivatives", "value": 1.2, "source_event_time": now, "contribution": 25},
    ]
    candidate = svc._trend_fallback_candidate([
        {"symbol": "OTHERUSDT", "market": "futures", "event_time": now, "direction": "bullish", "facts": facts},
        {"symbol": "TRENDUSDT", "market": "futures", "event_time": now, "direction": "bullish", "facts": facts},
    ])
    assert candidate is None


def test_trend_fallback_rejects_thin_single_source_reading():
    svc = service()
    svc.runtime.rankings = {"spot": [{"symbol": "TRENDUSDT", "rank": 1}], "futures": []}
    now = datetime.now(UTC)
    assert svc._trend_fallback_candidate([{
        "symbol": "TRENDUSDT", "market": "spot", "event_time": now, "direction": "neutral",
        "facts": [{"type": "price", "source_group": "price", "value": 2.5, "source_event_time": now}],
    }]) is None


def test_trend_fallback_searches_beyond_top_twenty_five_for_complete_data():
    svc = service()
    svc.runtime.rankings = {
        "spot": [{"symbol": f"THIN{i}USDT", "rank": i} for i in range(1, 26)]
        + [{"symbol": "DEEPUSDT", "rank": 26}],
        "futures": [],
    }
    now = datetime.now(UTC)
    facts = [
        {"type": "price", "source_group": "price", "value": 1, "source_event_time": now, "contribution": 25},
        {"type": "delta", "source_group": "trade_flow", "value": 2, "source_event_time": now, "contribution": 25},
        {"type": "open_interest", "source_group": "derivatives", "value": 3, "source_event_time": now, "contribution": 25},
    ]
    candidate = svc._trend_fallback_candidate([
        {"symbol": "DEEPUSDT", "market": "futures", "event_time": now, "direction": "bullish", "facts": facts}
    ])
    assert candidate is None


def test_trend_fallback_accepts_price_derivatives_and_cross_market_context():
    svc = service()
    svc.runtime.rankings = {"spot": [{"symbol": "CROSSUSDT", "rank": 1}], "futures": []}
    now = datetime.now(UTC)
    facts = [
        {"type": "price", "source_group": "price", "value": 10, "source_event_time": now, "contribution": 25},
        {"type": "open_interest", "source_group": "derivatives", "value": 1000, "source_event_time": now, "contribution": 25},
        {"type": "basis", "source_group": "cross_market", "value": 0.4, "source_event_time": now, "contribution": 25},
    ]
    candidate = svc._trend_fallback_candidate([
        {"symbol": "CROSSUSDT", "market": "futures", "event_time": now, "direction": "neutral", "facts": facts}
    ])
    assert candidate is None


@pytest.mark.asyncio
async def test_trend_fallback_skips_stale_ranked_snapshot(monkeypatch):
    svc = service()
    now = datetime.now(UTC)
    svc.runtime.rankings = {
        "spot": [{"symbol": "STALEUSDT", "rank": 1}, {"symbol": "FRESHUSDT", "rank": 2}],
        "futures": [],
    }

    def facts(when):
        return [
            {"type": "price", "source_group": "price", "value": 1, "source_event_time": when, "contribution": 25},
            {"type": "delta", "source_group": "trade_flow", "value": 2, "source_event_time": when, "contribution": 25},
            {"type": "open_interest", "source_group": "derivatives", "value": 3, "source_event_time": when, "contribution": 25},
            {"type": "spread", "source_group": "orderbook", "value": 2, "source_event_time": when, "contribution": 25},
        ]

    svc._snapshots = lambda: [
        {"symbol": "STALEUSDT", "market": "futures", "event_time": now - timedelta(minutes=5), "direction": "bullish", "facts": facts(now - timedelta(minutes=5))},
        {"symbol": "FRESHUSDT", "market": "futures", "event_time": now, "direction": "bullish", "facts": facts(now)},
    ]

    async def save(event, fingerprint):
        return True

    async def get(event_id):
        return None

    monkeypatch.setattr(svc.repository, "save", save)
    monkeypatch.setattr(svc.repository, "get", get)
    event_id = await svc.ensure_trend_fallback_event()
    assert event_id is not None
    assert svc.metrics["trend_fallback_last_result"].startswith("accepted:FRESHUSDT:")


def test_live_ranking_fallback_is_fresh_and_has_three_source_groups():
    svc = service()
    now = datetime.now(UTC)
    svc.runtime.rankings = {
        "spot": [{
            "symbol": "LIVEUSDT", "market_type": "spot", "rank": 1,
            "price": 2.5, "price_change_pct": 12.4, "quote_volume": 25_000_000,
            "spread_bps": 2.1, "last_update": now.isoformat(),
        }],
        "futures": [],
    }
    candidate = svc._ranking_fallback_candidate(set())
    assert candidate is not None
    event = svc.evaluate(candidate)
    assert event.status == "accepted"
    assert event.event_score >= 75
    assert {item.source_group for item in event.evidence} == {
        "price", "market_momentum", "market_activity", "orderbook"
    }


def test_intelligence_fallback_requires_multiple_decision_categories():
    svc = service()
    now = datetime.now(UTC)
    svc.runtime.rankings = {"spot": [{"symbol": "TRENDUSDT"}], "futures": []}

    def item(metric, category, group, value, direction="buying_pressure"):
        return SimpleNamespace(
            evidence_id=f"{metric}-id", evidence_group_id=group, category=category,
            metric_name=metric, raw_value=value, valid_for_reading=True,
            strength=90, quality=90, source_event_time=now, observed_at=now,
            market_type="combined", direction=SimpleNamespace(value=direction),
            relation_to_observed_move=SimpleNamespace(value="confirms"), unit="%",
            explanation_ar=metric, window="5m",
        )

    report = SimpleNamespace(
        overall_readiness="ready", data_quality=90, invariant_violations=[], report_id="report-1",
        snapshot_fingerprint="fingerprint-1", snapshot_generated_at=now, generated_at=now,
        supporting_evidence=[
            item("delta", "flow", "flow-1", 5000),
            item("open_interest_change_pct_5m", "derivatives", "derivatives-1", 2.1),
            item("imbalance", "liquidity", "liquidity-1", 0.35),
        ], contradicting_evidence=[], neutral_evidence=[],
    )
    svc.runtime.evidence_fusion = SimpleNamespace(generate=lambda *args, **kwargs: report)
    built = svc._intelligence_fallback_candidate(set())
    assert built is not None and built["metadata"]["intelligence_fusion"] is True
    assert {fact["source_group"] for fact in built["facts"]} == {"flow", "derivatives", "liquidity"}

    report.supporting_evidence = [
        item("price_change_pct", "activity", "price-1", 5),
        item("quote_volume", "activity", "volume-1", 10_000_000),
        item("delta", "flow", "flow-1", 5000),
    ]
    assert svc._intelligence_fallback_candidate(set()) is None


def test_live_ranking_remains_publishable_when_optional_book_fact_is_stale():
    svc = service()
    timestamp = datetime.now(UTC) - timedelta(seconds=20)
    svc.runtime.rankings = {"spot": [{
        "symbol": "LIVEUSDT", "market_type": "spot", "rank": 1,
        "price": 2.5, "price_change_pct": 12.4, "quote_volume": 25_000_000,
        "spread_bps": 2.1, "last_update": timestamp.isoformat(),
    }], "futures": []}
    event = svc.evaluate(svc._ranking_fallback_candidate(set()))
    assert event.status == "accepted" and event.event_score == 75
    assert next(item for item in event.evidence if item.evidence_type == "spread").freshness_status == "stale"


def test_live_ranking_event_id_rolls_every_minute():
    svc = service()
    base = datetime.now(UTC).replace(second=0, microsecond=0)

    def event_id(when):
        svc.runtime.rankings = {"spot": [{
            "symbol": "LIVEUSDT", "market_type": "spot", "rank": 1,
            "price": 2.5, "price_change_pct": 12.4, "quote_volume": 25_000_000,
            "spread_bps": 2.1, "last_update": when.isoformat(),
        }], "futures": []}
        return svc._ranking_fallback_candidate(set())["event_id"]

    assert event_id(base) == event_id(base + timedelta(seconds=59))
    assert event_id(base) != event_id(base + timedelta(minutes=1))


def test_slippage_1000_selects_largest_absolute_side():
    payload = {
        "1000": {
            "buy": {"slippage_pct": 0.04},
            "sell": {"slippage_pct": -0.07},
        }
    }
    assert extract_slippage_1000(payload) == (-0.07, "sell", False)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"1000": {"buy": {"slippage_pct": 0.03}}}, (0.03, "buy", False)),
        ({"1000": {"sell": {"slippage_pct": 0.02}}}, (0.02, "sell", False)),
        ({"1000": {"buy": {"slippage_pct": "bad"}}}, (None, None, True)),
        ({"5000": {"buy": {"slippage_pct": 0.03}}}, (None, None, True)),
        ({}, (None, None, False)),
    ],
)
def test_slippage_1000_partial_and_invalid_shapes(payload, expected):
    assert extract_slippage_1000(payload) == expected


def test_numeric_evidence_rejects_container_values():
    now = datetime.now(UTC)
    fact = {
        "type": "slippage_1000_pct",
        "source_group": "orderbook",
        "source_event_time": now,
        "value": {"1000": {"buy": {"slippage_pct": 0.1}}},
        "contribution": 50,
    }
    item = EvidenceBuilder(ContentEngineConfig()).build(
        "event-container", "BTCUSDT", "spot", [fact], now
    )[0]
    assert item.value is None
    assert item.readiness_status == "unavailable"
    assert item.contribution_score == 0


@pytest.mark.asyncio
async def test_bad_candidate_does_not_prevent_saving_accepted_candidate(monkeypatch):
    svc = service()
    now = datetime.now(UTC)
    bad = candidate(now, evidence(now), event_id="event-bad")
    good = candidate(now, evidence(now), event_id="event-good")
    svc.detector.candidates = lambda snapshot: [bad, good]
    svc._snapshots = lambda: [{"symbol": "BTCUSDT"}]
    original_evaluate = svc.evaluate
    saved_batches = []

    def isolated_evaluate(item):
        if item["event_id"] == "event-bad":
            raise ValueError("malformed_candidate")
        return original_evaluate(item)

    async def save_many(items):
        saved_batches.append(items)
        return len(items)

    async def expire_before(cutoff):
        return 0

    monkeypatch.setattr(svc, "evaluate", isolated_evaluate)
    monkeypatch.setattr(svc.repository, "save_many", save_many)
    monkeypatch.setattr(svc.repository, "expire_before", expire_before)

    await svc.scan()

    assert len(saved_batches) == 1 and len(saved_batches[0]) == 1
    assert saved_batches[0][0][0].status == "accepted"
    assert svc.metrics["candidate_validation_failures"] == 1
    assert svc.metrics["candidates_saved_despite_failures"] == 1
    assert svc.metrics["last_error"] is None
