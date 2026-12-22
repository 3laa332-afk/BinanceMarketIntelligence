from __future__ import annotations

from unittest.mock import patch

import pytest

from app.engines.derivatives_state_engine import describe_derivatives
from dashboard.cards import render_detail_cards
from dashboard.phase23_presentation import (
    cluster_card,
    deduplicate_cluster_rows,
    derivatives_card,
    format_compound_number,
    format_directional_percent,
    large_trade_card,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (-2.14, "-2.14%"),
        (2.14, "+2.14%"),
        (-0.0, "محايد — 0.0000%"),
        (-0.000001, "محايد — 0.0000%"),
    ],
)
def test_directional_percent_sign_is_before_number(value, expected):
    assert format_directional_percent(value) == expected


def test_funding_negative_zero_is_neutral():
    assert (
        format_directional_percent(-0.0, precision=4, neutral_precision=4, scale=100)
        == "محايد — 0.0000%"
    )
    assert (
        format_directional_percent(0.000055, precision=4, neutral_precision=4, scale=100)
        == "+0.0055%"
    )


def test_missing_cvd_is_not_contradicting_evidence():
    result = describe_derivatives(
        {
            "price_change_pct": 1.2,
            "open_interest_change_pct": 0.8,
            "cvd": None,
            "funding_rate": 0.0001,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": True,
            "liquidations_1m": 0,
            "oi_sample_count": 3,
        }
    )
    assert result["contradicting_evidence"] == []
    assert "تدفق الصفقات CVD" in result["missing_data"]


def test_liquidation_zero_ready_unready_and_disconnected_are_distinct():
    common = {
        "price_change_pct": 1,
        "open_interest_change_pct": 1,
        "cvd": 10,
        "funding_rate": 0.0001,
    }
    observed_zero = describe_derivatives(
        {
            **common,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": True,
            "liquidations_1m": 0,
        }
    )
    unready = describe_derivatives(
        {
            **common,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": False,
            "liquidations_1m": None,
        }
    )
    disconnected = describe_derivatives(
        {
            **common,
            "liquidation_stream_status": "disconnected",
            "liquidation_data_ready": False,
            "liquidations_1m": None,
        }
    )
    assert observed_zero["liquidation_status"] == "لم تُرصد تصفيات خلال النافذة"
    assert unready["liquidation_status"] == "بيانات التصفيات غير جاهزة"
    assert disconnected["liquidation_status"] == "مصدر التصفيات غير متصل"


def test_missing_sources_add_no_automatic_score():
    minimal = describe_derivatives(
        {
            "price_change_pct": -2.14,
            "open_interest_change_pct": 0.0,
            "cvd": None,
            "funding_rate": None,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": False,
        }
    )
    explicit_missing = describe_derivatives(
        {
            "price_change_pct": -2.14,
            "open_interest_change_pct": 0.0,
            "cvd": None,
            "funding_rate": None,
            "liquidations_1m": None,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": False,
        }
    )
    assert minimal["evidence_score"] == explicit_missing["evidence_score"] == 17
    assert minimal["available_evidence_count"] == 2
    assert minimal["readiness"] == "تجمع العينات"


def test_apx_interpretation_uses_only_visible_available_values():
    result = describe_derivatives(
        {
            "price_change_pct": -2.14,
            "open_interest_change_pct": -0.0,
            "cvd": None,
            "funding_rate": 0.0,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": False,
            "oi_sample_count": 3,
        }
    )
    assert result["interpretation"] == (
        "انخفض السعر 2.14%، بينما لم يتغير OI بصورة معتبرة. "
        "بيانات CVD والتصفيات غير مكتملة، لذلك لا يمكن تحديد سبب الحركة بثقة."
    )


def test_derivatives_card_marks_all_numeric_fields_ltr_and_no_truncation():
    description = describe_derivatives(
        {
            "price_change_pct": -2.14,
            "open_interest_change_pct": 0.0,
            "cvd": None,
            "funding_rate": -0.0,
            "liquidation_stream_status": "connected",
            "liquidation_data_ready": False,
            "oi_sample_count": 3,
        }
    )
    card = derivatives_card(
        {
            "symbol": "APXUSDT",
            "state": {
                "price_change_pct": -2.14,
                "open_interest_change_pct": 0.0,
                "cvd": None,
                "funding_rate": -0.0,
            },
            "description": description,
        }
    )
    fields = {field.label: field for field in card.fields}
    for label in (
        "تغير السعر",
        "تغير الفائدة المفتوحة (OI)",
        "تدفق الصفقات (CVD)",
        "معدل التمويل (Funding)",
        "درجة الأدلة",
    ):
        assert fields[label].ltr_value
    assert fields["الأدلة المعارضة"].value == "الأدلة غير مكتملة"
    assert card.symbol == "APXUSDT"
    assert "..." not in " ".join(field.value for field in card.fields)
    assert card.interpretation.count(
        "النتيجة أولية لأن بيانات التصفيات أو CVD لم تكتمل بعد"
    ) == 1

    with patch("dashboard.cards.st.markdown") as markdown:
        render_detail_cards([card])
    html = markdown.call_args.args[0]
    assert '<span class="bmi-ltr">APXUSDT</span>' in html
    assert html.count("APXUSDT") == 1
    assert "0.00%+" not in html
    assert "0.00%-" not in html
    assert "text-overflow" not in html


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (-2_810, "-2.81 ألف USDT"),
        (715.48, "+715.48 USDT"),
        (-918.28, "-918.28 USDT"),
    ],
)
def test_compound_usdt_keeps_sign_number_scale_and_unit_in_order(value, expected):
    assert format_compound_number(value, unit=" USDT", signed=True, compact=True) == expected


def test_simplified_large_trade_translates_severity_and_has_human_event_marker():
    card = large_trade_card(
        {
            "symbol": "BTCUSDT",
            "market_type": "futures",
            "aggressive_side": "buy",
            "notional_usdt": 2_810,
            "price": 100,
            "size_vs_median": 4.2,
            "price_impact_bps": None,
            "severity": "very_large",
            "event_time": "2026-07-29T10:11:12.345000+00:00",
        }
    )
    fields = {field.label: field.value for field in card.fields}
    rendered = " ".join((card.title, card.interpretation, *fields.values()))
    assert fields["الشدة"] == "كبيرة جدًا"
    assert fields["تمييز الحدث"] == "10:11:12.345"
    assert fields["أثر السعر"] == "لم تتوفر عينة كافية لقياس أثر الصفقة"
    assert "very_large" not in rendered
    assert "large" not in rendered
    assert "USDT ألف 2.81-" not in rendered


def test_cluster_uses_arabic_flow_labels_and_correct_composite_order():
    card = cluster_card(
        {
            "symbol": "BTCUSDT",
            "market_type": "futures",
            "aggressive_side": "sell",
            "trade_count": 3,
            "total_notional_usdt": 2_810,
            "delta": -2_810,
            "duration_seconds": 5,
            "price_change_bps": 32.15,
            "absorption": "unclear",
        }
    )
    fields = {field.label: field.value for field in card.fields}
    assert fields["الحجم الإجمالي"] == "2.81 ألف USDT"
    assert fields["صافي التدفق"] == "-2.81 ألف USDT"
    assert fields["تغير السعر"] == "+32.15 نقطة أساس"
    assert "Delta" not in fields


def test_overlapping_cluster_display_dedup_does_not_mutate_raw_rows():
    rows = [
        {
            "cluster_id": "new",
            "market_type": "futures",
            "symbol": "BTCUSDT",
            "aggressive_side": "buy",
            "largest_trade": 5_000,
            "duration_seconds": 4,
            "event_time": "2026-07-29T10:00:05+00:00",
        },
        {
            "cluster_id": "old",
            "market_type": "futures",
            "symbol": "BTCUSDT",
            "aggressive_side": "buy",
            "largest_trade": 5_000,
            "duration_seconds": 3,
            "event_time": "2026-07-29T10:00:04+00:00",
        },
        {
            "cluster_id": "independent",
            "market_type": "futures",
            "symbol": "BTCUSDT",
            "aggressive_side": "buy",
            "largest_trade": 7_000,
            "duration_seconds": 2,
            "event_time": "2026-07-29T10:00:04+00:00",
        },
    ]
    original = [dict(row) for row in rows]
    visible = deduplicate_cluster_rows(rows)
    assert [row["cluster_id"] for row in visible] == ["new", "independent"]
    assert rows == original


def test_evidence_text_order_is_unambiguous_and_multiline():
    description = {
        "readiness": "جزئية",
        "evidence_score": 24,
        "available_evidence_count": 3,
        "total_evidence_count": 5,
        "evidence_contributions": [
            {
                "label": "تغير السعر",
                "points": 12,
                "reason": "حركة معتبرة",
            },
            {
                "label": "تغير الفائدة المفتوحة OI",
                "points": 5,
                "reason": "لم يتغير بصورة معتبرة",
            },
            {
                "label": "تدفق الصفقات CVD",
                "points": 10,
                "reason": "متاح دون تباعد واضح",
            },
        ],
        "supporting_evidence": ["السعر وOI متوافقان"],
        "contradicting_evidence": [],
        "missing_data": ["تصفيات آخر دقيقة"],
        "liquidation_status": "بيانات التصفيات غير جاهزة",
        "interpretation": "حالة أولية. بيانات التصفيات غير مكتملة.",
    }
    card = derivatives_card({"symbol": "APXUSDT", "state": {}, "description": description})
    fields = {field.label: field for field in card.fields}
    assert fields["درجة الأدلة"].value == ("24/100 — ثلاثة أدلة متاحة من أصل خمسة")
    assert fields["مساهمة الأدلة"].multiline
    assert fields["مساهمة الأدلة"].value.splitlines() == [
        "• تغير السعر: 12 نقطة — حركة معتبرة",
        "• تغير OI: 5 نقطة — تغير غير معتبر",
        "• CVD: 10 نقطة — متاح دون تباعد واضح",
    ]
    rendered = " ".join(field.value for field in card.fields)
    for forbidden in (
        "USDT ألف 2.81-",
        "very_large",
        "0.0000 — محايد %",
        "3 من 5 أدلة متاحة",
    ):
        assert forbidden not in rendered
