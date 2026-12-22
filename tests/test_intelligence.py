from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.engines.evidence_fusion_engine import CALCULATION_VERSION, EvidenceFusionEngine
from app.models.intelligence import EvidenceAvailability, EvidenceRelation
from app.models.market import NormalizedTrade
from app.orderbooks.book import LocalOrderBook
from app.storage.database import Database
from dashboard.intelligence_presentation import present_evidence


class PairEngine:
    def __init__(self):
        self.calculated_at = datetime.now(UTC).isoformat()

    def analyze(self, symbol: str) -> dict:
        return {
            "symbol": symbol,
            "basis": {
                "basis_pct": 0.12,
                "calculated_at": self.calculated_at,
                "readiness": "ready",
            },
        }


def runtime(*, stale: bool = False):
    now = datetime.now(UTC) - timedelta(minutes=5) if stale else datetime.now(UTC)
    return SimpleNamespace(
        settings=SimpleNamespace(stale_after_seconds=90),
        latest={
            ("spot", "BTCUSDT"): {
                "price": 64000,
                "price_change_pct": 1.2,
                "quote_volume": 1_000_000,
                "trade_rate": 12,
                "rate_ready": True,
                "delta": 500,
                "cvd": 1000,
                "spread_bps": 0.5,
                "imbalance": -0.2,
                "last_update": now,
                "last_trade_time": now,
                "ticker_last_update": now,
                "last_book_time": now,
                "funding_last_update": now,
                "oi_last_update": now,
            },
            ("futures", "BTCUSDT"): {
                "price": 64076,
                "price_change_pct": 1.1,
                "quote_volume": 2_000_000,
                "trade_rate": None,
                "rate_ready": False,
                "delta": 300,
                "cvd": 900,
                "funding_rate": 0.01,
                "open_interest_change_pct_5m": None,
                "spread_bps": 0.8,
                "imbalance": 0.1,
                "last_update": now,
                "last_trade_time": now,
                "ticker_last_update": now,
                "last_book_time": now,
                "funding_last_update": now,
                "oi_last_update": now,
            },
        },
        spot_futures=PairEngine(),
        database=SimpleNamespace(errors=0),
    )


def test_normalization_preserves_raw_and_separates_formatting():
    engine = EvidenceFusionEngine(runtime())
    item = next(item for item in engine.collect("BTCUSDT", "combined") if item.metric_name == "delta")
    assert item.raw_value == 500
    assert item.formatted_value != str(item.raw_value)
    assert item.availability == EvidenceAvailability.AVAILABLE
    assert item.source_event_time is not None
    assert 0 <= item.freshness_seconds < 10


def test_missing_warming_and_stale_are_not_neutral_or_supporting():
    warm = EvidenceFusionEngine(runtime()).collect("BTCUSDT", "combined")
    trade_rate = next(
        item
        for item in warm
        if item.market_type == "futures" and item.metric_name == "trade_rate"
    )
    assert trade_rate.availability == EvidenceAvailability.WARMING_UP
    assert trade_rate.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    stale = EvidenceFusionEngine(runtime(stale=True)).collect("BTCUSDT", "spot")
    assert all(item.availability == EvidenceAvailability.STALE for item in stale)
    assert all(item.relation_to_observed_move == EvidenceRelation.INSUFFICIENT for item in stale)


def test_correlated_delta_cvd_are_not_counted_as_independent():
    evidence = EvidenceFusionEngine(runtime()).collect("BTCUSDT", "spot")
    delta = next(item for item in evidence if item.metric_name == "delta")
    cvd = next(item for item in evidence if item.metric_name == "cvd")
    assert delta.evidence_group_id == cvd.evidence_group_id
    assert cvd.relation_to_observed_move == EvidenceRelation.NOT_APPLICABLE


def test_scores_do_not_reward_missing_or_create_opportunity_probability():
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT", "combined")
    payload = report.model_dump(mode="json")
    score_keys = {score["key"] for score in payload["scores"]}
    assert "opportunity" not in score_keys
    assert "probability" not in str(payload).lower()
    assert report.data_completeness < 100
    derivative = next(score for score in report.scores if score.key == "derivatives")
    assert derivative.value is None
    assert derivative.quality is not None
    assert derivative.observed_strength_label_ar in {"منخفضة", "متوسطة", "مرتفعة"}


def test_same_snapshot_is_deduplicated_and_report_is_deterministic():
    engine = EvidenceFusionEngine(runtime())
    # Keep the synthetic input fresh even if the full suite is under load.
    stable_time = datetime.now(UTC) + timedelta(seconds=5)
    for state in engine.runtime.latest.values():
        for field in (
            "last_update",
            "last_trade_time",
            "ticker_last_update",
            "last_book_time",
            "funding_last_update",
            "oi_last_update",
        ):
            state[field] = stable_time
    first = engine.generate("BTCUSDT")
    second = engine.generate("BTCUSDT")
    assert first.report_id == second.report_id
    assert engine.reports_deduplicated == 1
    assert first.snapshot_fingerprint == second.snapshot_fingerprint


def test_report_exposes_supporting_contradicting_and_missing():
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT")
    assert not report.supporting_evidence
    assert not report.contradicting_evidence
    assert report.missing_evidence
    assert any(
        item.window_mismatch_reason for item in report.neutral_evidence
        if item.metric_name == "delta"
    )
    assert report.conditions_to_monitor
    assert report.invalidation_of_current_reading
    assert all("احتمال نجاح" not in item for item in report.limitations)


@pytest.mark.asyncio
async def test_intelligence_storage_migration_dedup_and_history():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT").model_dump(mode="json")
    assert await database.save_intelligence_report(report)
    assert not await database.save_intelligence_report(report)
    count, rows = await database.intelligence_history("BTCUSDT", "combined", 10, 0)
    assert count == 1
    assert rows[0]["snapshot_fingerprint"] == report["snapshot_fingerprint"]
    await database.close()


def test_phase31_ui_has_no_ellipsis_or_ranking():
    source = Path("dashboard/app.py").read_text(encoding="utf-8")
    section = source[source.index("with tab_intelligence:") : source.index("with tab_details:")]
    assert "ellipsis" not in section
    assert "ترتيب العملات" not in section
    assert "إنشاء التقرير الآن" in section
    assert "هذا تقرير تعليمي مبني على بيانات السوق العامة" in section


def test_missing_quality_is_none_and_excluded_from_report_average():
    engine = EvidenceFusionEngine(runtime())
    collected = engine.collect("BTCUSDT", "combined")
    report = engine.generate("BTCUSDT", "combined")
    assert report.missing_evidence
    assert all(item.quality is None for item in report.missing_evidence)
    measured = [item.quality for item in collected if item.quality is not None]
    assert report.data_quality == pytest.approx(sum(measured) / len(measured), abs=0.01)


def test_flow_clarity_is_coverage_aware_when_cvd_is_missing():
    fixture = runtime()
    fixture.latest[("spot", "BTCUSDT")]["cvd"] = None
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "spot")
    flow = next(score for score in report.scores if score.key == "flow")
    assert flow.coverage == 50
    assert flow.value is None
    assert flow.independent_groups == 1
    assert flow.observed_strength_label_ar == "خط الأساس غير جاهز"


def test_positive_delta_with_falling_price_is_described_as_divergence():
    fixture = runtime()
    fixture.latest[("spot", "BTCUSDT")]["price_change_pct"] = -2.14
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "spot")
        if item.metric_name == "delta"
    )
    assert delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    assert delta.window_compatible is False
    assert "النافذتان مختلفتان" in delta.explanation_ar


def test_basis_readiness_is_independent_from_lead_lag():
    item = next(
        item
        for item in EvidenceFusionEngine(runtime()).collect("BTCUSDT", "combined")
        if item.metric_name == "basis_pct"
    )
    assert item.availability == EvidenceAvailability.AVAILABLE
    assert item.readiness == "ready"


def test_funding_raw_decimal_is_preserved_and_displayed_as_percent():
    item = next(
        item
        for item in EvidenceFusionEngine(runtime()).collect("BTCUSDT", "futures")
        if item.metric_name == "funding_rate"
    )
    assert item.raw_value == 0.01
    assert item.formatted_value == "+1.0000 %"


def test_dynamic_summary_risks_and_data_limitations_are_separate():
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT", "combined")
    assert "تغير 24 ساعة في سوق فوري" in report.executive_summary_ar
    assert "لا تُصنف علاقة تغير 24 ساعة" in report.executive_summary_ar
    assert report.data_limitations
    assert all("غير مكتمل" not in risk for risk in report.structural_risks)
    assert any("انتظر اكتمال" in item for item in report.conditions_to_monitor)


def test_phase31_ui_uses_arabic_readiness_and_display_names():
    source = Path("dashboard/app.py").read_text(encoding="utf-8")
    section = source[source.index("with tab_intelligence:") : source.index("with tab_details:")]
    assert '"ready": "جاهز"' in section
    assert "present_evidence" in section
    assert "جودة المصادر:" in section
    assert "المخاطر البنيوية في السوق" in section
    assert "قيود جودة البيانات" in section


def test_cache_key_rejects_legacy_calculation_version():
    engine = EvidenceFusionEngine(runtime())
    current = engine.generate("BTCUSDT", "combined")
    legacy = current.model_copy(
        update={"calculation_version": "3.1.0", "data_quality": 0, "report_source": "cache"}
    )
    engine._cache[
        ("BTCUSDT", "combined", current.snapshot_fingerprint, "3.1.0")
    ] = legacy
    rebuilt = engine.generate("BTCUSDT", "combined", force_rebuild=True)
    assert rebuilt.calculation_version == CALCULATION_VERSION
    assert rebuilt.data_quality and rebuilt.data_quality > 0
    assert rebuilt.report_source == "generated"


@pytest.mark.asyncio
async def test_sqlite_keeps_legacy_version_as_history_not_current():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    current = EvidenceFusionEngine(runtime()).generate("BTCUSDT").model_dump(mode="json")
    legacy = dict(current)
    legacy["report_id"] = "legacy-report"
    legacy["calculation_version"] = "3.1.0"
    assert await database.save_intelligence_report(legacy)
    assert await database.save_intelligence_report(current)
    _, rows = await database.intelligence_history("BTCUSDT", "combined", 10, 0)
    statuses = {row["calculation_version"]: row["version_status"] for row in rows}
    assert statuses["3.1.0"] == "legacy"
    assert statuses[CALCULATION_VERSION] == "current"
    assert all(row["report_source"] == "history" for row in rows)
    await database.close()


def test_source_freshness_uses_metric_specific_timestamps():
    fixture = runtime()
    state = fixture.latest[("spot", "BTCUSDT")]
    now = datetime.now(UTC)
    state.update(
        ticker_last_update=now - timedelta(seconds=40),
        last_trade_time=now - timedelta(seconds=2),
        last_book_time=now - timedelta(seconds=5),
    )
    evidence = EvidenceFusionEngine(fixture).collect("BTCUSDT", "spot")
    ages = {item.metric_name: item.freshness_seconds for item in evidence}
    assert ages["price_change_pct"] == pytest.approx(40, abs=1)
    assert ages["delta"] == pytest.approx(2, abs=1)
    assert ages["spread_bps"] == pytest.approx(5, abs=1)


@pytest.mark.asyncio
async def test_full_snapshot_storage_api_and_simple_presentation_path():
    fixture = runtime()
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    fixture.database = database
    fixture.evidence_fusion = EvidenceFusionEngine(fixture)
    api = FastAPI()
    api.include_router(router)
    api.state.runtime = fixture
    client = TestClient(api)
    trade_observed_at = datetime.now(UTC) + timedelta(seconds=5)
    for state in fixture.latest.values():
        for field in (
            "last_update",
            "last_trade_time",
            "ticker_last_update",
            "last_book_time",
            "funding_last_update",
            "oi_last_update",
        ):
            state[field] = trade_observed_at

    response = client.get(
        "/intelligence/report/BTCUSDT",
        params={"market_type": "combined", "include_raw": True},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["calculation_version"] == CALCULATION_VERSION
    assert payload["data_quality"] > 0
    assert not payload["invariant_violations"]
    flow = next(score for score in payload["scores"] if score["key"] == "flow")
    assert flow["independent_groups"] > 0
    assert flow["coverage"] > 0
    basis = next(
        item
        for bucket in (
            "supporting_evidence",
            "contradicting_evidence",
            "neutral_evidence",
        )
        for item in payload[bucket]
        if item["metric_name"] == "basis_pct"
    )
    assert basis not in payload["missing_evidence"]
    assert payload["sections"]["execution"]["readiness"] == "partial"

    evidence_response = client.get(
        "/intelligence/report/BTCUSDT/evidence",
        params={"market_type": "combined", "include_raw": True},
    )
    assert evidence_response.status_code == 200
    delta = next(
        item for item in evidence_response.json()["items"] if item["metric_name"] == "delta"
    )
    simple = present_evidence(delta)
    assert simple["label"].startswith("صافي تدفق الصفقات")
    assert "delta" not in simple["label"].lower()
    assert simple["market"] in {"فوري", "عقود"}
    assert simple["window"] != "غير محددة"

    history = client.get("/intelligence/report/BTCUSDT/history").json()
    assert history["count"] == 1
    assert history["items"][0]["report_source"] == "history"
    await database.close()


def test_24h_price_and_one_minute_delta_never_create_divergence():
    fixture = runtime()
    fixture.latest[("spot", "BTCUSDT")]["price_change_pct"] = -5
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "spot")
        if item.metric_name == "delta"
    )
    assert delta.window_compatible is False
    assert delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    assert "24 ساعة" in delta.window_mismatch_reason


def test_same_trade_window_can_create_a_classified_divergence():
    fixture = runtime()
    now = datetime.now(UTC)
    fixture.latest[("spot", "BTCUSDT")].update(
        trade_rate_window_seconds=60,
        last_trade_time=now,
        delta=500,
    )
    historical = []
    for index in range(1, 7):
        event_time = now - timedelta(seconds=60 * index + 10)
        historical.extend(
            [
                NormalizedTrade(
                    market_type="spot",
                    symbol="BTCUSDT",
                    event_time=event_time,
                    receive_time=event_time,
                    source="fixture",
                    trade_id=10 + index * 2,
                    price=100,
                    quantity=1,
                    quote_quantity=20,
                    side="buy",
                ),
                NormalizedTrade(
                    market_type="spot",
                    symbol="BTCUSDT",
                    event_time=event_time + timedelta(seconds=1),
                    receive_time=event_time + timedelta(seconds=1),
                    source="fixture",
                    trade_id=11 + index * 2,
                    price=100,
                    quantity=1,
                    quote_quantity=10,
                    side="sell",
                ),
            ]
        )
    fixture.trade_flow = SimpleNamespace(
        trades={
            ("spot", "BTCUSDT"): [
                *historical,
                NormalizedTrade(
                    market_type="spot",
                    symbol="BTCUSDT",
                    event_time=now - timedelta(seconds=40),
                    receive_time=now - timedelta(seconds=40),
                    source="fixture",
                    trade_id=1,
                    price=100,
                    quantity=1,
                    quote_quantity=100,
                    side="buy",
                ),
                NormalizedTrade(
                    market_type="spot",
                    symbol="BTCUSDT",
                    event_time=now,
                    receive_time=now,
                    source="fixture",
                    trade_id=2,
                    price=99,
                    quantity=1,
                    quote_quantity=99,
                    side="buy",
                ),
            ]
        }
    )
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "spot")
        if item.metric_name == "delta"
    )
    assert delta.window_compatible is True
    assert delta.comparison_value == pytest.approx(-1)
    assert delta.relation_to_observed_move == EvidenceRelation.CONTRADICTS


def test_cvd_uses_session_window_not_delta_window_and_explains_opposite_sign():
    fixture = runtime()
    fixture.latest[("futures", "BTCUSDT")].update(
        trade_rate_window_seconds=60,
        delta=128.04,
        cvd=-1610,
    )
    evidence = EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
    delta = next(item for item in evidence if item.metric_name == "delta")
    cvd = next(item for item in evidence if item.metric_name == "cvd")
    assert delta.window == "دقيقة واحدة"
    assert cvd.window == "منذ بدء جلسة النظام"
    assert cvd.window != delta.window
    assert "لا يُقارن عدديًا مباشرة" in cvd.explanation_ar
    assert "غير مثبت الدلالة" in cvd.explanation_ar


def test_unavailable_evidence_cannot_report_ready_readiness():
    fixture = runtime()
    fixture.latest[("futures", "BTCUSDT")]["open_interest_change_pct_5m"] = None
    oi = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "open_interest_change_pct_5m"
    )
    assert oi.availability == EvidenceAvailability.WARMING_UP
    assert oi.readiness != "ready"
    assert oi.engine_status == "running"
    assert oi.sample_status == "warming_up"


def test_freshness_policy_uses_collector_cadence_and_excludes_stale():
    fixture = runtime()
    now = datetime.now(UTC)
    state = fixture.latest[("spot", "BTCUSDT")]
    state.update(
        ticker_last_update=now - timedelta(seconds=70),
        last_trade_time=now - timedelta(seconds=95),
        last_book_time=now - timedelta(seconds=2),
        last_book_source="websocket",
    )
    evidence = EvidenceFusionEngine(fixture).collect("BTCUSDT", "spot")
    ticker = next(item for item in evidence if item.metric_name == "price_change_pct")
    delta = next(item for item in evidence if item.metric_name == "delta")
    spread = next(item for item in evidence if item.metric_name == "spread_bps")
    assert ticker.expected_update_interval == 60
    assert ticker.availability == EvidenceAvailability.AVAILABLE
    assert ticker.freshness_status == "متأخر"
    assert delta.expected_update_interval == 1
    assert delta.availability == EvidenceAvailability.STALE
    assert delta.quality is None
    assert delta.freshness_status == "قديم ومستبعد من القراءة"
    assert spread.expected_update_interval == 0.2


def test_axis_semantics_separate_quality_coverage_alignment_and_intensity():
    fixture = runtime()
    fixture.latest[("futures", "BTCUSDT")]["funding_rate"] = 0.0001
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "combined")
    activity = next(score for score in report.scores if score.key == "activity")
    derivatives = next(score for score in report.scores if score.key == "derivatives")
    basis = next(score for score in report.scores if score.key == "spot_futures")
    assert activity.value is None
    assert activity.observed_strength_label_ar == "غير محسوبة"
    assert activity.coverage > 0 and activity.quality is not None
    assert derivatives.value is None
    assert derivatives.observed_strength_label_ar == "منخفضة"
    assert derivatives.quality is not None
    assert basis.value is None
    assert basis.observed_strength_label_ar in {"متوسطة", "منخفضة"}
    assert basis.coverage == 100


def test_monitoring_does_not_claim_delta_and_cvd_have_same_direction():
    fixture = runtime()
    fixture.latest[("futures", "BTCUSDT")].update(delta=128.04, cvd=-1610)
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "combined")
    text = " ".join(report.conditions_to_monitor)
    assert "في الاتجاه نفسه" not in text
    assert "Delta" in text
    assert "CVD" in text


def test_execution_summary_contains_available_spreads_and_missing_components():
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT", "combined")
    execution = report.sections["execution"]
    assert execution["readiness"] == "partial"
    assert len(execution["available_ar"]) == 2
    assert "لا يمكن تقييم التنفيذ كاملًا" in execution["summary_ar"]
    assert "Depth/Imbalance غير مكتملة" in execution["missing_ar"]


def economic_fixture(
    *,
    price_move_bps: float,
    spread_bps: float,
    delta: float = 500,
    with_baseline: bool = True,
) -> SimpleNamespace:
    fixture = runtime()
    now = datetime.now(UTC)
    state = fixture.latest[("futures", "BTCUSDT")]
    state.update(
        trade_rate_window_seconds=60,
        last_trade_time=now,
        last_book_time=now,
        last_book_source="websocket",
        spread_bps=spread_bps,
        delta=delta,
        price=100 * (1 + price_move_bps / 10_000),
    )
    trades = []
    if with_baseline:
        for index in range(1, 7):
            event_time = now - timedelta(seconds=60 * index + 10)
            trades.extend(
                [
                    NormalizedTrade(
                        market_type="futures",
                        symbol="BTCUSDT",
                        event_time=event_time,
                        receive_time=event_time,
                        source="fixture",
                        trade_id=100 + index * 2,
                        price=100,
                        quantity=1,
                        quote_quantity=20,
                        side="buy",
                    ),
                    NormalizedTrade(
                        market_type="futures",
                        symbol="BTCUSDT",
                        event_time=event_time + timedelta(seconds=1),
                        receive_time=event_time + timedelta(seconds=1),
                        source="fixture",
                        trade_id=101 + index * 2,
                        price=100,
                        quantity=1,
                        quote_quantity=10,
                        side="sell",
                    ),
                ]
            )
    trades.extend(
        [
            NormalizedTrade(
                market_type="futures",
                symbol="BTCUSDT",
                event_time=now - timedelta(seconds=40),
                receive_time=now - timedelta(seconds=40),
                source="fixture",
                trade_id=1,
                price=100,
                quantity=1,
                quote_quantity=delta,
                side="buy" if delta >= 0 else "sell",
            ),
            NormalizedTrade(
                market_type="futures",
                symbol="BTCUSDT",
                event_time=now,
                receive_time=now,
                source="fixture",
                trade_id=2,
                price=100 * (1 + price_move_bps / 10_000),
                quantity=1,
                quote_quantity=1,
                side="buy",
            ),
        ]
    )
    fixture.trade_flow = SimpleNamespace(trades={("futures", "BTCUSDT"): trades})
    return fixture


@pytest.mark.parametrize("price_move_bps", [-0.37, -0.66])
def test_price_move_at_or_below_spread_never_contradicts(price_move_bps):
    fixture = economic_fixture(price_move_bps=price_move_bps, spread_bps=0.66)
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.price_noise_floor_bps == pytest.approx(0.66)
    assert delta.price_move_significant is False
    assert delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    assert "السعر شبه ثابت" in delta.explanation_ar


def test_large_opposing_move_and_significant_delta_can_contradict():
    fixture = economic_fixture(price_move_bps=-5, spread_bps=0.5)
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.baseline_ready is True
    assert delta.delta_significant is True
    assert delta.price_move_significant is True
    assert delta.relation_to_observed_move == EvidenceRelation.CONTRADICTS


def test_delta_without_baseline_never_confirms_or_contradicts():
    fixture = economic_fixture(
        price_move_bps=-5,
        spread_bps=0.5,
        with_baseline=False,
    )
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.baseline_ready is False
    assert delta.delta_significant is None
    assert delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    assert "خط أساس التدفق" in delta.explanation_ar


def test_small_delta_does_not_raise_conflict_score():
    fixture = economic_fixture(price_move_bps=-5, spread_bps=0.5, delta=5)
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "futures")
    conflict = next(score for score in report.scores if score.key == "conflict")
    delta = next(
        item
        for item in report.neutral_evidence
        if item.metric_name == "delta"
    )
    assert delta.delta_significant is False
    assert conflict.value == 0


def test_significant_delta_inside_noise_describes_unproven_absorption():
    fixture = economic_fixture(price_move_bps=0.2, spread_bps=0.8)
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.delta_significant is True
    assert delta.price_move_significant is False
    assert "امتصاصًا محتملًا" in delta.explanation_ar
    assert "لا يثبت الامتصاص" in delta.explanation_ar


def test_tick_size_is_used_when_larger_than_spread():
    fixture = economic_fixture(price_move_bps=0.5, spread_bps=0.1)
    book = LocalOrderBook("futures", "BTCUSDT")
    book.status = "synchronized"
    book.last_update_at = datetime.now(UTC)
    book.bids = {Decimal("99.99"): Decimal(1), Decimal("99.98"): Decimal(1)}
    book.asks = {Decimal("100.01"): Decimal(1), Decimal("100.02"): Decimal(1)}
    fixture.orderbooks = SimpleNamespace(
        get=lambda market, symbol: book if (market, symbol) == ("futures", "BTCUSDT") else None
    )
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.tick_size_bps is not None
    assert delta.price_noise_floor_bps == pytest.approx(delta.tick_size_bps)
    assert "tick" in delta.significance_reason


def test_stale_spread_is_not_used_as_live_noise_floor():
    fixture = economic_fixture(price_move_bps=0.2, spread_bps=10)
    fixture.latest[("futures", "BTCUSDT")]["last_book_time"] = datetime.now(
        UTC
    ) - timedelta(minutes=5)
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.spread_bps is None
    assert delta.price_noise_floor_bps != 10
    assert "microstructure" in delta.significance_reason


def test_rolling_mad_is_used_when_larger_than_spread():
    fixture = economic_fixture(price_move_bps=0.2, spread_bps=0.1)
    now = datetime.now(UTC)
    trades = fixture.trade_flow.trades[("futures", "BTCUSDT")]
    extra_prices = [100.01, 99.98, 100.04, 99.95, 100.08]
    extra = [
        NormalizedTrade(
            market_type="futures",
            symbol="BTCUSDT",
            event_time=now - timedelta(seconds=35 - index * 5),
            receive_time=now - timedelta(seconds=35 - index * 5),
            source="fixture",
            trade_id=500 + index,
            price=price,
            quantity=1,
            quote_quantity=1,
            side="buy",
        )
        for index, price in enumerate(extra_prices)
    ]
    fixture.trade_flow.trades[("futures", "BTCUSDT")] = sorted(
        [*trades, *extra],
        key=lambda trade: trade.event_time,
    )
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.rolling_noise_bps is not None
    assert delta.rolling_noise_bps > 0.1
    assert delta.price_noise_floor_bps == pytest.approx(delta.rolling_noise_bps)
    assert "MAD" in delta.significance_reason


def test_allo_fixture_does_not_contradict_inside_spread():
    fixture = economic_fixture(price_move_bps=-0.37, spread_bps=0.66, delta=759.96)
    fixture.latest[("futures", "BTCUSDT")]["symbol"] = "ALLOUSDT"
    delta = next(
        item
        for item in EvidenceFusionEngine(fixture).collect("BTCUSDT", "futures")
        if item.metric_name == "delta"
    )
    assert delta.price_move_bps == pytest.approx(-0.37)
    assert delta.price_noise_floor_bps == pytest.approx(0.66)
    assert delta.relation_to_observed_move == EvidenceRelation.INSUFFICIENT
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "combined")
    assert "داخل نطاق الضوضاء أو السبريد" in report.executive_summary_ar
    assert "حتى يكتمل خط أساس التدفق" not in report.executive_summary_ar
