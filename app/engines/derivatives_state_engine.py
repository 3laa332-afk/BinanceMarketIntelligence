from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

NEUTRAL_EPSILON = 0.01
EVIDENCE_SOURCES = (
    "price",
    "open_interest",
    "cvd",
    "funding",
    "liquidations",
)


def _available(value: Any) -> bool:
    return value is not None


def _liquidation_state(state: dict[str, Any]) -> tuple[str, bool]:
    source_status = str(state.get("liquidation_stream_status") or "unknown")
    value = state.get("liquidations_1m")
    ready = bool(state.get("liquidation_data_ready", value is not None))
    if source_status in {"disconnected", "unavailable"}:
        return "مصدر التصفيات غير متصل", False
    if not ready or value is None:
        return "بيانات التصفيات غير جاهزة", False
    if float(value) == 0:
        return "لم تُرصد تصفيات خلال النافذة", True
    return f"تصفيات آخر دقيقة: {float(value):,.2f} USDT", True


def describe_derivatives(state: dict[str, Any]) -> dict[str, Any]:
    price_change = state.get("price_change_pct")
    oi_change = state.get("open_interest_change_pct")
    cvd = state.get("cvd")
    funding = state.get("funding_rate")
    liquidations = state.get("liquidations_1m")
    liquidation_status, liquidation_available = _liquidation_state(state)

    missing: list[str] = []
    for name, value in (
        ("تغير السعر", price_change),
        ("تغير الفائدة المفتوحة OI", oi_change),
        ("تدفق الصفقات CVD", cvd),
        ("معدل التمويل Funding", funding),
    ):
        if not _available(value):
            missing.append(name)
    if not liquidation_available:
        missing.append("تصفيات آخر دقيقة")

    supporting: list[str] = []
    contradicting: list[str] = []
    contributions: list[dict[str, Any]] = []
    classification = "بيانات غير كافية"
    legacy_classification = classification

    if _available(price_change):
        price_points = 12 if abs(float(price_change)) >= NEUTRAL_EPSILON else 5
        contributions.append(
            {
                "source": "price",
                "label": "تغير السعر",
                "points": price_points,
                "reason": "حركة معتبرة" if price_points == 12 else "حركة محايدة",
            }
        )
    if _available(oi_change):
        oi_points = 12 if abs(float(oi_change)) >= NEUTRAL_EPSILON else 5
        contributions.append(
            {
                "source": "open_interest",
                "label": "تغير الفائدة المفتوحة OI",
                "points": oi_points,
                "reason": "تغير معتبر" if oi_points == 12 else "لم يتغير بصورة معتبرة",
            }
        )

    if _available(price_change) and _available(oi_change):
        price = float(price_change)
        oi = float(oi_change)
        if abs(price) < NEUTRAL_EPSILON or abs(oi) < NEUTRAL_EPSILON:
            classification = "حالة غير واضحة"
            legacy_classification = classification
        elif price > 0 and oi > 0:
            classification = "بناء مراكز جديدة محتمل أثناء الصعود"
            legacy_classification = "بناء مراكز جديدة محتمل"
            supporting.append("السعر وOI يرتفعان داخل النافذة نفسها")
        elif price > 0 and oi < 0:
            classification = "إغلاق مراكز Short أو تخفيف مراكز محتمل"
            legacy_classification = "تغطية Short محتملة"
            supporting.append("السعر يرتفع بينما OI ينخفض")
        elif price < 0 and oi > 0:
            classification = "بناء مراكز جديدة محتمل أثناء الهبوط"
            legacy_classification = "بناء Short محتمل"
            supporting.append("السعر ينخفض بينما OI يرتفع")
        else:
            classification = "إغلاق مراكز Long أو تخفيف مراكز محتمل"
            legacy_classification = "إغلاق Long محتمل"
            supporting.append("السعر وOI ينخفضان داخل النافذة نفسها")

    divergences: list[str] = []
    if _available(cvd):
        cvd_points = 10
        reason = "متاح دون تباعد واضح"
        if _available(price_change):
            if float(price_change) > 0 and float(cvd) < 0:
                reason = "تباعد سلبي مع ارتفاع السعر"
                divergences.append("تباعد بين السعر وضغط الصفقات يحتاج مراقبة")
                contradicting.append("السعر يرتفع بينما CVD سلبي")
            elif float(price_change) < 0 and float(cvd) > 0:
                reason = "تباعد إيجابي مع انخفاض السعر"
                divergences.append("امتصاص أو تباعد محتمل")
                contradicting.append("السعر ينخفض بينما CVD إيجابي")
            else:
                supporting.append("CVD لا يعارض اتجاه تغير السعر")
        contributions.append(
            {
                "source": "cvd",
                "label": "تدفق الصفقات CVD",
                "points": cvd_points,
                "reason": reason,
            }
        )

    funding_extreme = _available(funding) and abs(float(funding)) >= 0.001
    oi_elevated = abs(float(state.get("open_interest_zscore") or 0)) >= 2
    if _available(funding):
        contributions.append(
            {
                "source": "funding",
                "label": "معدل التمويل Funding",
                "points": 12 if funding_extreme else 7,
                "reason": "متطرف" if funding_extreme else "ضمن النطاق المعتاد",
            }
        )
        if funding_extreme:
            supporting.append("Funding متطرف مقارنة بالحد الوصفي")
            if oi_elevated:
                classification = "ازدحام اتجاهي محتمل"

    liquidation_led = liquidation_available and float(liquidations or 0) >= 1_000_000
    if liquidation_available:
        contributions.append(
            {
                "source": "liquidations",
                "label": "تصفيات آخر دقيقة",
                "points": 14 if liquidation_led else 6,
                "reason": ("قيمة مرتفعة" if liquidation_led else "لا يوجد اندفاع تصفية"),
            }
        )
        if liquidation_led:
            classification = "الحركة مرتبطة بتصفية مراكز محتملة"
            supporting.append("قيمة التصفية الحديثة مرتفعة")

    freshness_values = [
        state.get("oi_freshness"),
        state.get("funding_freshness"),
    ]
    stale = any(value == "stale" for value in freshness_values)
    if stale:
        classification = "بيانات غير كافية"
        legacy_classification = classification
        missing.append("بيانات حديثة متزامنة")

    available_sources = {item["source"] for item in contributions}
    available_count = len(available_sources)
    sample_count = int(state.get("oi_sample_count") or 0)
    if available_count == 0:
        readiness = "غير متاحة"
    elif sample_count < 2 and "open_interest" in available_sources:
        readiness = "تجمع العينات"
    elif available_count == len(EVIDENCE_SOURCES) and not stale:
        readiness = "مكتملة"
    else:
        readiness = "جزئية"

    # Missing sources contribute zero points: there is no automatic base score.
    evidence_score = min(95.0, float(sum(item["points"] for item in contributions)))
    if contradicting:
        evidence_score = max(0.0, evidence_score - 5 * len(contradicting))
    if stale:
        evidence_score = 0.0

    if (
        _available(price_change)
        and float(price_change) < -NEUTRAL_EPSILON
        and _available(oi_change)
        and abs(float(oi_change)) < NEUTRAL_EPSILON
    ):
        interpretation = (
            f"انخفض السعر {abs(float(price_change)):.2f}%، بينما لم يتغير OI بصورة معتبرة. "
        )
    elif (
        _available(price_change)
        and float(price_change) > NEUTRAL_EPSILON
        and _available(oi_change)
        and abs(float(oi_change)) < NEUTRAL_EPSILON
    ):
        interpretation = (
            f"ارتفع السعر {abs(float(price_change)):.2f}%، بينما لم يتغير OI بصورة معتبرة. "
        )
    else:
        interpretation = f"{classification}. "
    incomplete_names = []
    if not _available(cvd):
        incomplete_names.append("CVD")
    if not liquidation_available:
        incomplete_names.append("التصفيات")
    if incomplete_names:
        interpretation += (
            f"بيانات {' و'.join(incomplete_names)} غير مكتملة، لذلك لا يمكن تحديد سبب الحركة بثقة."
        )
    else:
        interpretation += "النتيجة وصفية وتحتاج قراءة الأدلة المؤيدة والمعارضة."

    last_update = state.get("last_rest_update") or state.get("last_update")
    freshness = "unavailable"
    if isinstance(last_update, datetime):
        freshness = "live" if (datetime.now(UTC) - last_update).total_seconds() <= 90 else "stale"
    return {
        "state": classification,
        "classification": legacy_classification,
        "interpretation": interpretation,
        "readiness": readiness,
        "evidence_score": evidence_score,
        "available_evidence_count": available_count,
        "total_evidence_count": len(EVIDENCE_SOURCES),
        "evidence_contributions": contributions,
        "supporting_evidence": supporting,
        "contradicting_evidence": contradicting,
        "missing_data": list(dict.fromkeys(missing)),
        "liquidation_status": liquidation_status,
        "invalidation_conditions": [
            "تقادم إحدى السلاسل الزمنية",
            "تغير اتجاه السعر أو الفائدة المفتوحة داخل النافذة",
        ],
        "sample_count": sample_count,
        "time_window": "60s",
        "data_freshness": freshness,
        "divergences": divergences,
        "funding_extreme": funding_extreme,
        "liquidation_led_possible": liquidation_led,
        "evidence": supporting,
        "probabilistic": True,
    }
