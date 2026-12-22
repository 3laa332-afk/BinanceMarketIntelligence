from __future__ import annotations

from datetime import UTC, datetime, timedelta

import requests
from test_intelligence import runtime

from app.engines.evidence_fusion_engine import EvidenceFusionEngine
from app.models.intelligence import EvidenceAvailability
from dashboard.api_errors import safe_api_error


def test_futures_scope_does_not_require_spot_or_basis():
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT", "futures")
    items = (
        report.supporting_evidence
        + report.contradicting_evidence
        + report.neutral_evidence
        + report.missing_evidence
    )
    assert items
    assert {item.market_type for item in items} == {"futures"}
    assert not any(item.metric_name == "basis_pct" for item in items)
    assert report.completeness_breakdown["not_required_for_scope"] == 0


def test_spot_scope_does_not_require_futures():
    report = EvidenceFusionEngine(runtime()).generate("BTCUSDT", "spot")
    items = (
        report.supporting_evidence
        + report.contradicting_evidence
        + report.neutral_evidence
        + report.missing_evidence
    )
    assert items
    assert {item.market_type for item in items} == {"spot"}
    assert not any(item.metric_name in {"funding_rate", "open_interest_change_pct_5m"} for item in items)


def test_combined_scope_survives_partial_sources():
    fixture = runtime()
    fixture.latest.pop(("spot", "BTCUSDT"))
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "combined")
    assert report.requested_market == "combined"
    assert report.data_completeness < 100
    assert report.completeness_breakdown["required_sources"] > 0
    assert report.missing_evidence


def test_non_subscribed_source_is_not_described_as_collecting():
    fixture = runtime()
    fixture.deep_symbols = {"spot": set(), "futures": {"BTCUSDT"}}
    fixture.advanced_symbols = {"spot": set(), "futures": {"BTCUSDT"}}
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "spot")
    delta = next(item for item in report.missing_evidence if item.metric_name == "delta")
    assert delta.availability == EvidenceAvailability.NOT_SUBSCRIBED
    assert delta.source_status == "not_subscribed"
    assert delta.wait_can_improve is False
    assert report.completeness_breakdown["not_subscribed_deep_analysis"] >= 1


def test_stale_evidence_is_not_ready_for_reading():
    fixture = runtime()
    old = datetime.now(UTC) - timedelta(minutes=5)
    fixture.latest[("futures", "BTCUSDT")]["last_trade_time"] = old
    report = EvidenceFusionEngine(fixture).generate("BTCUSDT", "futures")
    delta = next(item for item in report.missing_evidence if item.metric_name == "delta")
    assert delta.valid_for_reading is False
    assert delta.availability == EvidenceAvailability.STALE
    assert delta.freshness_status != "حديث"


def test_safe_ui_error_includes_reference_scope_and_symbol():
    error = safe_api_error(
        requests.ReadTimeout("report timed out"),
        "/intelligence/report/BTCUSDT",
        (("market_type", "futures"), ("include_raw", False)),
    )
    assert len(error["error_reference"]) == 10
    assert error["error_reference"] in error["detail"]
    assert error["requested_scope"] == "futures"
    assert error["requested_symbol"] == "BTCUSDT"
    assert "مهلة" in error["detail"]
