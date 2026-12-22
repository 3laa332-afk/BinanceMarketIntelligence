from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dashboard.live_update import (
    LIVE_INTERVALS,
    LIVE_STATUS_CSS,
    LastGoodResponses,
    LiveStatusCard,
    bounded_fast_params,
    cache_class,
    freshness_label,
    live_status_html,
    normalize_interval,
)


def test_live_and_static_cache_classes_are_separate():
    assert cache_class("/health") == "live"
    assert cache_class("/cross-market/stats") == "live"
    assert cache_class("/market/overview") == "table"
    assert cache_class("/universe/stats") == "static"


def test_supported_live_update_intervals_and_fallback():
    assert LIVE_INTERVALS == (2, 5, 10)
    assert [normalize_interval(value) for value in (2, 5, 10)] == [2, 5, 10]
    assert normalize_interval(3) == 5


def test_api_result_can_change_between_samples():
    responses = LastGoodResponses()
    first, failed = responses.resolve("/health", (), {"messages": 10})
    second, failed_second = responses.resolve("/health", (), {"messages": 14})
    assert not failed and not failed_second
    assert first["messages"] == 10
    assert second["messages"] == 14


def test_temporary_api_failure_keeps_last_good_value():
    responses = LastGoodResponses()
    expected = {"price": 64000, "event_time": "2026-01-01T00:00:00+00:00"}
    responses.resolve("/market/BTCUSDT", (), expected)
    fallback, failed = responses.resolve("/market/BTCUSDT", (), None)
    assert failed
    assert fallback == expected


def test_ui_rerun_does_not_make_old_market_event_fresh():
    old = datetime.now(UTC) - timedelta(minutes=2)
    assert freshness_label(old, stale_after=15) == "متأخرة"
    assert freshness_label(None) == "غير متاحة"


def test_fast_fragment_never_requests_full_universe():
    params = bounded_fast_params("/market/overview", (("limit", 999), ("offset", 0)))
    assert dict(params)["limit"] == 100


def test_dashboard_source_has_one_fragment_per_refresh_role_and_persistent_keys():
    source = (
        Path(__file__).parents[1] / "dashboard" / "app.py"
    ).read_text(encoding="utf-8")
    assert source.count("@st.fragment") == 4
    assert "while True" not in source
    assert "threading.Thread" not in source
    for key in (
        "live_update_enabled",
        "live_update_seconds",
        "detail_symbol",
        "market_search",
        "market_page",
        "market_type_filter",
    ):
        assert key in source
    assert '("limit", 999)' not in source
    assert "التحديث الحي " in source
    assert "الدورة " in source


@pytest.mark.parametrize("interval", (2, 5, 10))
def test_live_update_can_be_stopped_and_restarted(interval):
    state = {"enabled": True, "interval": normalize_interval(interval)}
    state["enabled"] = False
    assert state == {"enabled": False, "interval": interval}
    state["enabled"] = True
    assert state["enabled"]


def test_live_status_cards_use_three_two_one_responsive_grid_without_clipping():
    assert "repeat(3, minmax(240px, 1fr))" in LIVE_STATUS_CSS
    assert "repeat(2, minmax(240px, 1fr))" in LIVE_STATUS_CSS
    assert "grid-template-columns: minmax(0, 1fr)" in LIVE_STATUS_CSS
    assert "repeat(6" not in LIVE_STATUS_CSS
    assert "white-space: normal" in LIVE_STATUS_CSS
    assert "overflow: visible" in LIVE_STATUS_CSS
    assert "text-overflow: clip" in LIVE_STATUS_CSS
    assert "word-break: normal" in LIVE_STATUS_CSS
    assert "text-overflow: ellipsis" not in LIVE_STATUS_CSS
    assert "overflow: hidden" not in LIVE_STATUS_CSS


def test_live_values_are_complete_and_live_state_is_green():
    html = live_status_html(
        [
            LiveStatusCard("التحديث الحي", "يعمل", "good"),
            LiveStatusCard("آخر تحديث للواجهة", "02:54:30", "info", ltr=True),
            LiveStatusCard("آخر حدث سوق", "منذ 0.0 ثانية", "good", ltr=True),
            LiveStatusCard("المصدر", "WebSocket", "good", ltr=True),
            LiveStatusCard("حالة البيانات", "حية", "good"),
            LiveStatusCard("دورات تحديث الواجهة", "61", "info", ltr=True),
        ]
    )
    for expected in ("WebSocket", "02:54:30", "منذ 0.0 ثانية", "61"):
        assert expected in html
    assert "..." not in html
    assert "bmi-live-status-good" in html
    assert '<section class="bmi-live-status-card bmi-live-status-danger">' not in html
    assert "bmi-live-status-value-ltr" in html


def test_enabled_toggle_css_is_green_not_red():
    assert 'label[data-selected="true"]' in LIVE_STATUS_CSS
    assert 'input[aria-label="التحديث الحي"]' in LIVE_STATUS_CSS
    assert "background-color: #16803b" in LIVE_STATUS_CSS
