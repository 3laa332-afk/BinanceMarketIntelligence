from __future__ import annotations

from typing import Any

READINESS_AR = {
    "ready": "جاهز",
    "partial": "جزئي",
    "warming_up": "يجمع العينات",
    "stale": "متأخر",
    "unavailable": "غير متاح",
    "available": "متاح",
    "insufficient": "غير مكتمل",
    "not_subscribed": "غير مشترك في التحليل العميق",
    "no_recent_events": "لم تصل أحداث حديثة",
    "source_disconnected": "المصدر غير متصل",
    "delayed": "متأخر ومستبعد من القراءة",
}
MARKET_AR = {"spot": "فوري", "futures": "عقود", "combined": "السوقان"}


def present_evidence(item: dict[str, Any]) -> dict[str, str]:
    """Build simple Arabic-only evidence text; raw names stay in advanced JSON."""
    age = item.get("freshness_seconds")
    move_significance = (
        "معتبرة"
        if item.get("price_move_significant") is True
        else "داخل الضوضاء"
        if item.get("price_move_significant") is False
        else "غير محسوبة"
    )
    delta_significance = (
        "المصدر متأخر ومستبعد"
        if item.get("freshness_status") != "حديث"
        else "خط الأساس غير جاهز"
        if item.get("baseline_ready") is False
        else "معتبر"
        if item.get("delta_significant") is True
        else "محدود"
        if item.get("delta_significant") is False
        else "غير محسوب"
    )
    relation = {
        "confirms": "مؤيدة",
        "contradicts": "معارضة",
        "insufficient": "غير مصنفة",
        "neutral": "محايدة",
        "not_applicable": "غير مستقلة",
    }.get(str(item.get("relation_to_observed_move")), "غير مصنفة")
    return {
        "label": str(item.get("display_name_ar") or "مقياس غير متاح"),
        "value": str(item.get("formatted_value") or "غير متاح"),
        "market": MARKET_AR.get(str(item.get("market_type")), "غير متاح"),
        "window": str(item.get("window") or "غير محددة"),
        "age": "غير متاح" if age is None else f"{float(age):.1f} ثانية",
        "market_event_age": (
            "غير متاح"
            if item.get("last_market_event_age_seconds") is None
            else f"{float(item['last_market_event_age_seconds']):.1f} ثانية"
        ),
        "window_age": (
            "غير متاح"
            if item.get("window_end_age_seconds") is None
            else f"{float(item['window_end_age_seconds']):.1f} ثانية"
        ),
        "snapshot_age": (
            "غير متاح"
            if item.get("snapshot_age_seconds") is None
            else f"{float(item['snapshot_age_seconds']):.1f} ثانية"
        ),
        "readiness": READINESS_AR.get(str(item.get("readiness")), "غير متاح"),
        "engine_status": (
            "المحرك يعمل"
            if item.get("engine_status") == "running"
            else "المحرك غير متاح"
        ),
        "sample_status": {
            "ready": "العينة مكتملة",
            "warming_up": "العينة تجمع البيانات",
            "incomplete": "العينة غير مكتملة",
            "stale": "العينة قديمة",
            "delayed": "العينة متأخرة ومستبعدة من القراءة",
            "not_subscribed": "غير مشترك في التحليل العميق",
            "no_recent_events": "لم تصل أحداث حديثة",
            "unavailable": "المصدر غير متصل",
        }.get(str(item.get("sample_status")), "حالة العينة غير متاحة"),
        "reading_validity": (
            "صالح للقراءة"
            if item.get("valid_for_reading") is True
            else "مستبعد من القراءة الحالية"
        ),
        "freshness": str(item.get("freshness_status") or "غير متاح"),
        "cadence": (
            "غير متاح"
            if item.get("expected_update_interval") is None
            else f"{float(item['expected_update_interval']):g} ثانية"
        ),
        "explanation": str(item.get("explanation_ar") or "لا يتوفر تفسير."),
        "move_significance": move_significance,
        "noise_floor": (
            "غير محسوب"
            if item.get("price_noise_floor_bps") is None
            else f"{float(item['price_noise_floor_bps']):.4f} نقطة أساس"
        ),
        "noise_reason": str(item.get("significance_reason") or ""),
        "delta_significance": delta_significance,
        "relation": relation,
    }
