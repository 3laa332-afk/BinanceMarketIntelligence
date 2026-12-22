from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from dashboard.cards import DetailCard, DetailField
from dashboard.phase23_presentation import format_compound_number

BASIS_LABELS = {
    "premium": "العقود بعلاوة",
    "discount": "العقود بخصم",
    "near_normal": "الفارق قريب من المعتاد",
    "unusual_deviation": "انحراف غير معتاد",
}
LEADER_LABELS = {
    "spot_leads": "مرشح سبق للسوق الفوري",
    "futures_leads": "مرشح سبق للعقود",
    "synchronous": "متزامنان تقريبًا",
    "inconclusive": "غير حاسم",
}
READINESS_LABELS = {
    "ready": "جاهزة",
    "warming_up": "تجمع العينات",
    "partial": "جزئية",
    "stale": "متأخرة",
    "unavailable": "غير متاحة",
}


def format_cross_market_price(value: Any) -> str:
    """Format display prices without changing the underlying numeric value."""
    if value is None:
        return "غير متاح"
    number = float(value)
    absolute = abs(number)
    if absolute >= 100:
        decimals = 2
    elif absolute >= 1:
        decimals = 4
    elif absolute == 0:
        decimals = 2
    else:
        leading_zeros = max(0, -math.floor(math.log10(absolute)) - 1)
        decimals = min(12, max(4, leading_zeros + 4))
    quantum = Decimal(1).scaleb(-decimals)
    rounded = Decimal(str(number)).quantize(quantum, rounding=ROUND_HALF_UP)
    rendered = f"{rounded:,.{decimals}f}"
    return rendered if absolute >= 100 else rendered.rstrip("0").rstrip(".")


def arabic_count(value: Any, singular: str, dual: str, plural: str) -> str:
    if value is None:
        return "غير متاح"
    count = max(0, int(float(value)))
    if count == 0:
        return f"0 {singular}"
    if count == 1:
        return singular
    if count == 2:
        return dual
    if 3 <= count <= 10:
        return f"{count} {plural}"
    return f"{count} {singular}"


def format_samples(value: Any) -> str:
    if value is None:
        return "غير متاح"
    count = max(0, int(float(value)))
    if count == 0:
        return "0 عينة"
    if count == 1:
        return "عينة واحدة"
    if count == 2:
        return "عينتان"
    if 3 <= count <= 10:
        return f"{count} عينات"
    return f"{count} عينة"


def format_pairs(value: Any) -> str:
    if value is None:
        return "غير متاح"
    count = max(0, int(float(value)))
    if count == 0:
        return "0 زوج"
    if count == 1:
        return "زوج واحد"
    if count == 2:
        return "زوجان"
    if 3 <= count <= 10:
        return f"{count} أزواج"
    return f"{count} زوجًا"


def format_seconds(value: Any) -> str:
    if value is None:
        return "غير متاح"
    number = float(value)
    if number == 1:
        return "ثانية واحدة"
    if number == 2:
        return "ثانيتان"
    return _number(number, 2, "ثانية")


def _number(value: Any, precision: int = 4, unit: str = "") -> str:
    if value is None:
        return "غير متاح"
    suffix = unit if unit in {"%", "/100"} or not unit else f" {unit}"
    return format_compound_number(float(value), precision=precision, unit=suffix)


def _signed(value: Any, precision: int, unit: str) -> str:
    if value is None:
        return "غير متاح"
    suffix = unit if unit == "%" or not unit else f" {unit}"
    return format_compound_number(
        float(value), precision=precision, unit=suffix, signed=True
    )


def _card_status(basis: dict[str, Any], lead: dict[str, Any]) -> tuple[str, str]:
    basis_readiness = basis.get("readiness")
    lead_readiness = lead.get("readiness")
    if basis_readiness == "stale" or lead_readiness == "stale":
        return "بيانات متأخرة", "warning"
    if lead_readiness == "ready":
        return "التحليل العميق جاهز", "good"
    if lead_readiness == "partial" and lead.get("sample_count", 0):
        return "السبق غير حاسم", "warning"
    if basis_readiness == "ready":
        return "المقارنة السعرية جاهزة", "good"
    return "تجمع العينات", "warning"


def _readiness_explanation(
    basis: dict[str, Any],
    lead: dict[str, Any],
    missing: list[str],
    *,
    lead_lag_eligible: bool,
) -> str:
    basis_reason = basis.get("reason")
    lead_reason = lead.get("reason")
    if basis_reason in {"spot_stale", "futures_stale"} or lead_reason == "source_stale":
        return "بيانات أحد السوقين متأخرة."
    if basis.get("readiness") == "ready" and lead.get("readiness") == "warming_up":
        if not lead_lag_eligible:
            return (
                "المقارنة السعرية جاهزة. التحليل العميق غير مفعّل لهذا الزوج "
                "ضمن طبقة المراقبة الحالية، لذلك لا يُنتظر ارتفاع عدد عيناته."
            )
        return "المقارنة السعرية جاهزة، والتحليل العميق لم يكتمل بعد."
    if lead_reason in {
        "insufficient_samples_or_coverage",
        "stability_below_threshold",
        "cross_window_consistency_not_met",
    }:
        return "لم تكتمل شروط التغطية والثبات."
    if "lead_lag" in missing or lead.get("readiness") in {None, "warming_up"}:
        return "تحليل السبق والتأخر ما زال يجمع العينات."
    return "لا توجد بيانات أساسية مفقودة."


def cross_market_card(row: dict[str, Any]) -> DetailCard:
    basis = row.get("basis") or {}
    lead = row.get("lead_lag") or {}
    symbol = str(row.get("symbol") or "غير متاح")
    status, tone = _card_status(basis, lead)
    lag_ms = lead.get("best_lag_ms")
    lag = (
        format_seconds(lag_ms / 1000)
        if isinstance(lag_ms, (int, float)) and lag_ms >= 1000
        else _number(lag_ms, 0, "مللي ثانية")
    )
    missing = row.get("missing_data") or []
    readiness_text = _readiness_explanation(
        basis,
        lead,
        missing,
        lead_lag_eligible=bool(row.get("lead_lag_eligible", True)),
    )
    interpretation = str(
        row.get("description")
        or "لا تكفي العينات الحالية لإنتاج مقارنة وصفية مستقرة."
    )
    return DetailCard(
        title="مقارنة الفوري والعقود",
        subtitle=status,
        symbol=symbol,
        tone=tone,
        fields=(
            DetailField(
                "سعر السوق الفوري",
                f"{format_cross_market_price(basis.get('spot_price'))} USDT"
                if basis.get("spot_price") is not None
                else "غير متاح",
                True,
            ),
            DetailField(
                "سعر العقود",
                f"{format_cross_market_price(basis.get('futures_price'))} USDT"
                if basis.get("futures_price") is not None
                else "غير متاح",
                True,
            ),
            DetailField("فارق السعر", _signed(basis.get("absolute_basis"), 2, "USDT"), True),
            DetailField("نسبة الفارق", _signed(basis.get("basis_pct"), 4, "%"), True),
            DetailField(
                "الفارق بالنقاط الأساسية",
                _signed(basis.get("basis_bps"), 2, "نقطة أساس"),
                True,
            ),
            DetailField(
                "حالة الفارق",
                BASIS_LABELS.get(str(basis.get("basis_state")), "بيانات غير كافية"),
            ),
            DetailField(
                "نتيجة تحليل السبق والتأخر",
                LEADER_LABELS.get(str(lead.get("leader")), "غير حاسم"),
            ),
            DetailField("مقدار التأخر", lag, True),
            DetailField(
                "جودة الدليل",
                (
                    _number(lead.get("evidence_score"), 0, "/100")
                    if lead.get("readiness") in {"ready", "partial"}
                    and lead.get("evidence_score") is not None
                    else "غير محسوبة بعد"
                ),
                True,
            ),
            DetailField("عدد العينات", format_samples(lead.get("sample_count")), True),
            DetailField(
                "عمر بيانات السوق الفوري",
                format_seconds(basis.get("spot_source_age_seconds")),
                True,
            ),
            DetailField("حالة اكتمال البيانات", readiness_text),
        ),
        interpretation=(
            f"{interpretation} "
            "الارتباط الإحصائي لا يثبت السببية ولا يمثل توصية تداول."
        ),
    )
