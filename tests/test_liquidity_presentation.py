import re
from copy import deepcopy

import pandas as pd
import pytest

from dashboard.liquidity_presentation import (
    DIRECTION_LABELS,
    MARKET_LABELS,
    VACUUM_COLUMNS,
    WALL_COLUMNS,
    format_price_pair,
    format_usdt,
    is_stable_pair,
    liquidity_health_label,
    sanitize_dataframe,
    sanitize_text,
    vacuum_simple_row,
    vacuum_table,
    wall_simple_row,
    wall_table,
    weakness_label,
    without_stable_pairs,
)


def vacuum_fixture(**overrides):
    row = {
        "vacuum_id": "long-technical-id",
        "symbol": "ZILUSDT",
        "market_type": "spot",
        "direction": "below",
        "start_price": 0.003104,
        "end_price": 0.003111,
        "tick_size": 0.000001,
        "width_pct": 0.2255,
        "liquidity_inside_usdt": 5.42,
        "neighboring_liquidity_usdt": 4930,
        "estimated_crossing_cost": 1238,
        "vacuum_score": 87,
        "detected_at": None,
    }
    row.update(overrides)
    return row


def wall_fixture(**overrides):
    row = {
        "wall_id": "long-wall-id",
        "symbol": "BTCUSDT",
        "market_type": "futures",
        "side": "bid",
        "price": 63000,
        "notional_usdt": 85000,
        "distance_pct": 0.35,
        "lifetime_seconds": 42,
        "status": "strengthened",
        "confidence": 88,
    }
    row.update(overrides)
    return row


def test_market_direction_and_health_are_fully_arabic():
    assert MARKET_LABELS == {"spot": "فوري", "futures": "عقود"}
    assert DIRECTION_LABELS == {"above": "أعلى السعر", "below": "أسفل السعر"}
    assert liquidity_health_label("healthy") == "سليمة"
    assert liquidity_health_label("starting") == "تجمع العينات"
    assert liquidity_health_label("stale") == "متأخرة"
    assert liquidity_health_label("other") == "غير متاحة"


def test_cheap_price_pair_uses_tick_precision_and_stays_distinct():
    start, end = format_price_pair(0.003104, 0.003111, 0.000001)
    assert start == "0.003104"
    assert end == "0.003111"
    assert start != end


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5.42, "5.42 USDT"),
        (4930, "4.93 ألف USDT"),
        (1_250_000, "1.25 مليون USDT"),
    ],
)
def test_usdt_compact_format(value, expected):
    assert format_usdt(value) == expected


def test_vacuum_simple_row_hides_ids_and_programming_fields_without_mutation():
    raw = vacuum_fixture()
    original = deepcopy(raw)
    displayed = vacuum_simple_row(raw)
    assert list(displayed) == VACUUM_COLUMNS
    assert "vacuum_id" not in displayed
    assert "market_type" not in displayed
    assert "wall_id" not in displayed
    assert displayed["السوق"] == "فوري"
    assert displayed["موقع المنطقة"] == "أسفل السعر"
    assert "ضعيفة جدًا" in displayed["نسبة ضعف السيولة"]
    assert "ليست إشارة دخول أو هدفًا سعريًا" in displayed["التفسير"]
    assert raw == original
    assert all(value is not None for value in displayed.values())


def test_above_interpretation_is_explicit():
    displayed = vacuum_simple_row(vacuum_fixture(direction="above"))
    assert displayed["موقع المنطقة"] == "أعلى السعر"
    assert "أعلى السعر" in displayed["التفسير"]


def test_wall_table_is_arabic_hides_id_and_translates_status():
    displayed = wall_simple_row(wall_fixture())
    assert list(displayed) == WALL_COLUMNS
    assert "wall_id" not in displayed
    assert displayed["نوع السوق"] == "عقود"
    assert displayed["نوع الجدار"] == "جدار شراء محتمل"
    assert displayed["الحالة"] == "ازدادت قوته"
    assert "ليس ضمانًا لارتداد السعر" in displayed["التفسير"]


def test_stable_pairs_are_excluded_only_from_default_view():
    rows = [
        {"symbol": "USDCUSDT"},
        {"symbol": "FDUSDUSDT"},
        {"symbol": "USD1USDT"},
        {"symbol": "BTCUSDT"},
    ]
    raw = deepcopy(rows)
    assert [row["symbol"] for row in without_stable_pairs(rows)] == ["BTCUSDT"]
    assert all(is_stable_pair(row["symbol"]) for row in rows[:3])
    assert rows == raw


def test_weakness_descriptions_cover_all_bands():
    assert "ضعيفة جدًا" in weakness_label(0.01)
    assert "ضعيفة" in weakness_label(0.10)
    assert "متوسطة" in weakness_label(0.30)
    assert "غير واضحة" in weakness_label(0.80)


@pytest.mark.parametrize(
    "dirty",
    [
        '<span class="pd-t"></span>MUBUSDT',
        "<span>فوري</span>",
        "<b>789.08</b>",
        '<div class="cell">0.0709%</div>',
    ],
)
def test_sanitizer_removes_all_html_and_tooltip_artifacts(dirty):
    clean = sanitize_text(dirty)
    assert not re.search(r"<[^>]*>", clean)
    assert "<span" not in clean
    assert "</span>" not in clean
    assert "pd-t" not in clean
    assert "class=" not in clean


def test_all_simplified_liquidity_dataframes_contain_plain_separate_text():
    frames = [vacuum_table([vacuum_fixture()]), wall_table([wall_fixture()])]
    frames.append(
        sanitize_dataframe(
            pd.DataFrame(
                [
                    {
                        "العملة": '<span class="pd-t"></span>MUBUSDT',
                        "السوق": "<span>فوري</span>",
                        "السعر": "<i>789.08</i>",
                        "النسبة": "<em>0.0709%</em>",
                    }
                ]
            )
        )
    )
    forbidden = re.compile(r"<[^>]*>|<span|</span>|pd-t|class=", re.IGNORECASE)
    for frame in frames:
        assert isinstance(frame, pd.DataFrame)
        for value in frame.astype(str).to_numpy().ravel():
            assert not forbidden.search(value)
    market = frames[-1].iloc[0]
    assert market.to_dict() == {
        "العملة": "MUBUSDT",
        "السوق": "فوري",
        "السعر": "789.08",
        "النسبة": "0.0709%",
    }
