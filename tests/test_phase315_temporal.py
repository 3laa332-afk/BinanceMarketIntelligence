from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.engines.evidence_fusion_engine import EvidenceFusionEngine
from app.engines.trade_flow_engine import TradeFlowEngine
from app.models.intelligence import EvidenceRelation
from app.models.market import NormalizedTrade


def _trade(
    event_time: datetime,
    trade_id: int,
    *,
    price: float = 100,
    quote: float = 10,
) -> NormalizedTrade:
    return NormalizedTrade(
        market_type="futures",
        symbol="BTCUSDT",
        event_time=event_time,
        receive_time=event_time,
        source="fixture",
        trade_id=trade_id,
        price=price,
        quantity=1,
        quote_quantity=quote,
        side="buy",
    )


def _runtime() -> SimpleNamespace:
    now = datetime.now(UTC)
    trades = []
    for index in range(1, 7):
        baseline_time = now - timedelta(seconds=60 * index + 10)
        trades.extend(
            [_trade(baseline_time, index * 2, quote=20), _trade(baseline_time + timedelta(seconds=1), index * 2 + 1)]
        )
    trades.extend(
        [_trade(now - timedelta(seconds=40), 100, quote=500), _trade(now, 101, price=100.05)]
    )
    return SimpleNamespace(
        settings=SimpleNamespace(stale_after_seconds=90),
        latest={
            ("futures", "BTCUSDT"): {
                "price": 100.05,
                "price_change_pct": 1,
                "quote_volume": 1_000_000,
                "trade_rate": 2,
                "trade_rate_ready": True,
                "trade_rate_window_seconds": 60,
                "trade_rate_sample_seconds": 60,
                "delta": 500,
                "cvd": 900,
                "spread_bps": 0.5,
                "imbalance": 0.1,
                "last_book_time": now,
                "last_book_source": "websocket",
                "ticker_last_update": now,
                "trade_flow_snapshot_at": now,
                "trade_flow_window_start": now - timedelta(seconds=60),
                "trade_flow_window_end": now,
                "trade_flow_first_trade_time": now - timedelta(seconds=40),
                "trade_flow_last_trade_time": now,
                "last_trade_time": now,
            }
        },
        trade_flow=SimpleNamespace(trades={("futures", "BTCUSDT"): trades}),
        spot_futures=SimpleNamespace(analyze=lambda symbol: {}),
        database=SimpleNamespace(errors=0),
    )


def _delta(report):
    return next(
        item
        for item in (
            report.supporting_evidence
            + report.contradicting_evidence
            + report.neutral_evidence
            + report.missing_evidence
        )
        if item.metric_name == "delta"
    )


def test_delayed_delta_cannot_confirm_and_fingerprint_changes():
    fixture = _runtime()
    engine = EvidenceFusionEngine(fixture)
    fresh = engine.generate("BTCUSDT", "futures", force_rebuild=True)
    assert _delta(fresh).relation_to_observed_move == EvidenceRelation.CONFIRMS

    old = datetime.now(UTC) - timedelta(seconds=48)
    fixture.latest[("futures", "BTCUSDT")].update(
        trade_flow_snapshot_at=old,
        trade_flow_window_end=old,
        trade_flow_last_trade_time=old,
        last_trade_time=old,
    )
    delayed = engine.generate("BTCUSDT", "futures", force_rebuild=True)
    delayed_delta = _delta(delayed)
    assert delayed_delta.freshness_status == "متأخر"
    assert delayed_delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    assert "العينة الزمنية متأخرة" in delayed_delta.explanation_ar
    assert fresh.snapshot_fingerprint != delayed.snapshot_fingerprint


def test_sqlite_save_time_is_not_an_event_time():
    fixture = _runtime()
    old = datetime.now(UTC) - timedelta(seconds=48)
    fixture.latest[("futures", "BTCUSDT")].update(
        last_update=datetime.now(UTC),
        trade_flow_window_end=old,
        trade_flow_last_trade_time=old,
        last_trade_time=old,
    )
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.source_event_time == old
    assert delta.freshness_seconds >= 47
    assert delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT


def test_delta_and_cvd_share_significance_and_stale_group_exclusion():
    fixture = _runtime()
    evidence = EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
    delta = next(item for item in evidence if item.metric_name == "delta")
    cvd = next(item for item in evidence if item.metric_name == "cvd")
    assert delta.group_context == cvd.group_context
    assert cvd.delta_significant == delta.delta_significant is True
    assert "غير مثبت الدلالة" not in cvd.explanation_ar

    old = datetime.now(UTC) - timedelta(seconds=48)
    fixture.latest[("futures", "BTCUSDT")].update(
        trade_flow_snapshot_at=old,
        trade_flow_window_end=old,
        trade_flow_last_trade_time=old,
        last_trade_time=old,
    )
    delayed = EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
    rows = [item for item in delayed if item.metric_name in {"delta", "cvd"}]
    assert all(item.freshness_status == "متأخر" for item in rows)
    assert all(item.relation_to_observed_move == EvidenceRelation.INSUFFICIENT for item in rows)


def test_empty_invalidation_has_explicit_fallback():
    fixture = _runtime()
    old = datetime.now(UTC) - timedelta(minutes=5)
    fixture.latest[("futures", "BTCUSDT")].update(
        ticker_last_update=old,
        trade_flow_window_end=old,
        trade_flow_last_trade_time=old,
        last_trade_time=old,
        last_book_time=old,
    )
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "futures")
    assert report.invalidation_of_current_reading == [
        (
            "لا توجد قراءة مكتملة حاليًا لإبطالها؛ أعد التقييم بعد وصول عينات حديثة "
            "واكتمال المصادر."
        )
    ]


def test_active_stream_advances_snapshot_while_quiet_symbol_invents_nothing():
    engine = TradeFlowEngine()
    now = datetime.now(UTC)
    first, _ = engine.ingest_realtime(_trade(now, 1))
    second_event = _trade(now + timedelta(seconds=2), 2)
    second, updated = engine.ingest_realtime(second_event)
    assert updated is True
    assert second.window_end > first.window_end
    assert second.last_trade_time == second_event.event_time
    assert ("futures", "ALLOUSDT", 60) not in engine.realtime_cache
