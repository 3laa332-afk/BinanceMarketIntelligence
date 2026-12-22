from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from dashboard.cards import DetailCard, DetailField
from dashboard.liquidity_presentation import MARKET_LABELS
from dashboard.presentation import format_price


def _text(value: Any, fallback: str = "غير متاح") -> str:
    return fallback if value is None or value == "" else str(value)


def _time(value: Any) -> str:
    if not value:
        return "غير متاح"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return "غير متاح"
    if not isinstance(value, datetime):
        return "غير متاح"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    seconds = max(0, (datetime.now(UTC) - value).total_seconds())
    if seconds < 60:
        return f"منذ {seconds:.0f} ثانية"
    return f"منذ {seconds / 60:.1f} دقيقة"


def _datetime(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=value.tzinfo or UTC)


def _event_stamp(value: Any) -> str:
    parsed = _datetime(value)
    if parsed is None:
        return "غير متاح"
    milliseconds = parsed.microsecond // 1000
    return f"{parsed:%H:%M:%S}.{milliseconds:03d}"


def format_compound_number(
    value: Any,
    *,
    unit: str = "",
    precision: int = 2,
    signed: bool = False,
    compact: bool = False,
    scale: float = 1.0,
    neutral_label: bool = False,
    neutral_precision: int = 4,
) -> str:
    if value is None:
        return "غير متاح"
    number = float(value) * scale
    epsilon = 0.5 * 10 ** (-precision)
    if neutral_label and abs(number) < epsilon:
        suffix = unit
        return f"محايد — {0.0:.{neutral_precision}f}{suffix}"
    compact_unit = ""
    if compact:
        absolute = abs(number)
        if absolute >= 1_000_000_000:
            number /= 1_000_000_000
            compact_unit = " مليار"
        elif absolute >= 1_000_000:
            number /= 1_000_000
            compact_unit = " مليون"
        elif absolute >= 1_000:
            number /= 1_000
            compact_unit = " ألف"
    if abs(number) < epsilon:
        number = 0.0
    prefix = "+" if signed and number > 0 else ""
    return f"{prefix}{number:,.{precision}f}{compact_unit}{unit}"


def format_directional_percent(
    value: Any,
    *,
    precision: int = 2,
    neutral_precision: int = 4,
    scale: float = 1.0,
) -> str:
    return format_compound_number(
        value,
        unit="%",
        precision=precision,
        signed=True,
        scale=scale,
        neutral_label=True,
        neutral_precision=neutral_precision,
    )


def _numeric_tone(value: Any, *, scale: float = 1.0) -> str:
    if value is None:
        return "missing"
    number = float(value) * scale
    if abs(number) < 5e-8:
        return "neutral"
    return "positive" if number > 0 else "negative"


def _format_cvd(value: Any) -> str:
    return format_compound_number(value, unit=" USDT", signed=True, compact=True)


SEVERITY_LABELS = {
    "large": "كبيرة",
    "very_large": "كبيرة جدًا",
    "extreme": "استثنائية",
    "aggressive_buy": "شراء عدواني",
    "aggressive_sell": "بيع عدواني",
}


def _evidence_count(value: int) -> str:
    labels = {
        0: "لا توجد أدلة متاحة",
        1: "دليل واحد متاح",
        2: "دليلان متاحان",
        3: "ثلاثة أدلة متاحة",
        4: "أربعة أدلة متاحة",
        5: "خمسة أدلة متاحة",
    }
    return labels.get(value, f"{value} أدلة متاحة")


def _count_word(value: int) -> str:
    return {
        0: "صفر",
        1: "واحد",
        2: "اثنين",
        3: "ثلاثة",
        4: "أربعة",
        5: "خمسة",
    }.get(value, str(value))


def deduplicate_cluster_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    intervals: list[tuple[tuple[str, str, str, float], datetime, datetime]] = []
    for row in rows:
        event_time = _datetime(row.get("event_time"))
        largest_trade = row.get("largest_trade")
        if event_time is None or largest_trade is None:
            kept.append(row)
            continue
        duration = max(0.0, float(row.get("duration_seconds") or 0))
        start = event_time - timedelta(seconds=duration)
        fingerprint = (
            str(row.get("market_type")),
            str(row.get("symbol")),
            str(row.get("aggressive_side")),
            round(float(largest_trade), 8),
        )
        duplicate = any(
            prior_fingerprint == fingerprint and start <= prior_end and event_time >= prior_start
            for prior_fingerprint, prior_start, prior_end in intervals
        )
        if duplicate:
            continue
        kept.append(row)
        intervals.append((fingerprint, start, event_time))
    return kept


def large_trade_card(row: dict[str, Any]) -> DetailCard:
    symbol = _text(row.get("symbol"))
    side = "شراء عدواني" if row.get("aggressive_side") == "buy" else "بيع عدواني"
    relative = float(row.get("size_vs_median") or row.get("relative_size") or 0)
    impact = row.get("price_impact_bps")
    notional = format_compound_number(row.get("notional_usdt"), unit=" USDT", compact=True)
    description = (
        f"نُفذت صفقة {side} كبيرة على {symbol} بقيمة "
        f"{notional}، وتعادل {relative:.1f} أضعاف "
        "الحجم الوسيط في النافذة الحالية. هذا نشاط عام منشور وليس توصية تنفيذ."
    )
    return DetailCard(
        title=f"صفقة {side} كبيرة",
        subtitle=MARKET_LABELS.get(str(row.get("market_type")), "سوق غير متاح"),
        fields=(
            DetailField("قيمة الصفقة", notional, ltr_value=True),
            DetailField("السعر", format_price(row.get("price")), ltr_value=True),
            DetailField(
                "مقارنة بالمعتاد",
                format_compound_number(relative, unit=" أضعاف", precision=1),
                ltr_value=True,
            ),
            DetailField(
                "أثر السعر",
                (
                    "لم تتوفر عينة كافية لقياس أثر الصفقة"
                    if impact is None
                    else format_compound_number(impact, unit=" نقطة أساس", signed=True)
                ),
                ltr_value=impact is not None,
            ),
            DetailField(
                "الشدة",
                SEVERITY_LABELS.get(str(row.get("severity")), "غير مصنفة"),
            ),
            DetailField("وقت الحدث", _time(row.get("event_time"))),
            DetailField(
                "تمييز الحدث",
                _event_stamp(row.get("event_time")),
                ltr_value=True,
            ),
        ),
        interpretation=description,
        tone="warning",
        symbol=symbol,
    )


def cluster_card(row: dict[str, Any]) -> DetailCard:
    symbol = _text(row.get("symbol"))
    side = "شراء عدواني" if row.get("aggressive_side") == "buy" else "بيع عدواني"
    absorption = {
        "possible_buy_absorption": "امتصاص شراء محتمل",
        "possible_sell_absorption": "امتصاص بيع محتمل",
        "unclear": "غير واضح",
    }.get(str(row.get("absorption")), "غير واضح")
    return DetailCard(
        title=f"تجمع {side}",
        subtitle=MARKET_LABELS.get(str(row.get("market_type")), "سوق غير متاح"),
        fields=(
            DetailField("عدد الصفقات", _text(row.get("trade_count"))),
            DetailField(
                "الحجم الإجمالي",
                format_compound_number(
                    row.get("total_notional_usdt"),
                    unit=" USDT",
                    compact=True,
                ),
                ltr_value=True,
            ),
            DetailField(
                "صافي التدفق",
                format_compound_number(
                    row.get("delta"),
                    unit=" USDT",
                    signed=True,
                    compact=True,
                ),
                ltr_value=True,
                tone=_numeric_tone(row.get("delta")),
            ),
            DetailField(
                "المدة",
                format_compound_number(
                    row.get("duration_seconds") or 0,
                    unit=" ثانية",
                ),
                ltr_value=True,
            ),
            DetailField(
                "تغير السعر",
                format_compound_number(
                    row.get("price_change_bps") or 0,
                    unit=" نقطة أساس",
                    signed=True,
                ),
                ltr_value=True,
                tone=_numeric_tone(row.get("price_change_bps")),
            ),
            DetailField("الامتصاص", absorption),
        ),
        interpretation=(
            f"رُصد تجمع من {row.get('trade_count', 0)} صفقات {side} على {symbol}. "
            f"تقييم الامتصاص: {absorption}. الوصف احتمالي ولا يمثل توصية."
        ),
        tone="info",
        symbol=symbol,
    )


def liquidation_card(row: dict[str, Any]) -> DetailCard:
    symbol = _text(row.get("symbol"))
    position = {
        "long": "تصفية مراكز شراء",
        "short": "تصفية مراكز بيع",
        "unknown": "جانب التصفية غير محدد",
    }.get(str(row.get("liquidated_position_side")), "جانب التصفية غير محدد")
    return DetailCard(
        title=position,
        subtitle="عقود USD-M | forceOrder عام",
        fields=(
            DetailField(
                "القيمة",
                format_compound_number(row.get("quote_quantity"), unit=" USDT", compact=True),
                ltr_value=True,
            ),
            DetailField(
                "السعر",
                format_price(row.get("average_price") or row.get("price")),
                ltr_value=True,
            ),
            DetailField("الكمية", _text(row.get("filled_quantity") or row.get("quantity"))),
            DetailField("الحالة", _text(row.get("order_status"))),
            DetailField("وقت الحدث", _time(row.get("event_time"))),
            DetailField("المصدر", "Binance USD-M forceOrder"),
        ),
        interpretation=(
            f"نشر تدفق Binance العام حدث {position} على {symbol} بقيمة "
            f"{format_compound_number(row.get('quote_quantity'), unit=' USDT', compact=True)}. "
            "التدفق محدود وقد لا يمثل "
            "جميع التصفيات التي حدثت في السوق."
        ),
        tone="warning",
        symbol=symbol,
    )


def derivatives_card(row: dict[str, Any]) -> DetailCard:
    symbol = _text(row.get("symbol"))
    state = row.get("state", row)
    description = row.get("description") or {}
    evidence = description.get("supporting_evidence") or []
    opposing = description.get("contradicting_evidence") or []
    missing = description.get("missing_data") or []
    readiness = str(description.get("readiness") or "غير متاحة")
    available_count = int(description.get("available_evidence_count") or 0)
    total_count = int(description.get("total_evidence_count") or 5)
    contributions = description.get("evidence_contributions") or []
    contribution_labels = {
        "تغير الفائدة المفتوحة OI": "تغير OI",
        "تدفق الصفقات CVD": "CVD",
        "معدل التمويل Funding": "Funding",
    }
    contribution_reasons = {
        "لم يتغير بصورة معتبرة": "تغير غير معتبر",
    }
    contribution_text = (
        "\n".join(
            "• "
            f"{contribution_labels.get(str(item.get('label')), item.get('label'))}: "
            f"{item.get('points', 0):g} نقطة — "
            f"{contribution_reasons.get(str(item.get('reason')), item.get('reason'))}"
            for item in contributions
        )
        or "لا توجد مساهمات متاحة"
    )
    opposing_text = (
        "الأدلة غير مكتملة"
        if readiness != "مكتملة" and not opposing
        else ("، ".join(opposing) or "لا توجد أدلة متعارضة")
    )
    liquidation_text = str(description.get("liquidation_status") or "بيانات التصفيات غير جاهزة")
    readiness_tone = {
        "مكتملة": "positive",
        "جزئية": "partial",
        "تجمع العينات": "partial",
        "غير متاحة": "missing",
    }.get(readiness, "missing")
    interpretation = _text(description.get("interpretation"), "بيانات غير كافية لتفسير الحالة.")
    if readiness != "مكتملة":
        incomplete_sources = []
        if any("تصفيات" in item for item in missing):
            incomplete_sources.append("التصفيات")
        if any("CVD" in item for item in missing):
            incomplete_sources.append("CVD")
        if incomplete_sources:
            leading = interpretation.split("بيانات ", 1)[0].rstrip()
            interpretation = (
                f"{leading} النتيجة أولية لأن بيانات "
                f"{' أو '.join(incomplete_sources)} لم تكتمل بعد. "
                "لا تكفي الأدلة المتاحة لتحديد العامل المسيطر بدقة."
            )
    return DetailCard(
        title="حالة المشتقات",
        subtitle="عقود USD-M | وصف احتمالي متعدد المصادر",
        fields=(
            DetailField(
                "تغير السعر",
                format_directional_percent(state.get("price_change_pct")),
                ltr_value=True,
                tone=_numeric_tone(state.get("price_change_pct")),
            ),
            DetailField(
                "تغير الفائدة المفتوحة (OI)",
                format_directional_percent(state.get("open_interest_change_pct")),
                ltr_value=True,
                tone=_numeric_tone(state.get("open_interest_change_pct")),
            ),
            DetailField(
                "تدفق الصفقات (CVD)",
                _format_cvd(state.get("cvd")),
                ltr_value=True,
                tone=_numeric_tone(state.get("cvd")),
            ),
            DetailField(
                "معدل التمويل (Funding)",
                format_directional_percent(
                    state.get("funding_rate"),
                    precision=4,
                    neutral_precision=4,
                    scale=100,
                ),
                ltr_value=True,
                tone=_numeric_tone(state.get("funding_rate")),
            ),
            DetailField(
                "تصفيات آخر دقيقة",
                liquidation_text,
                tone=(
                    "missing"
                    if "غير" in liquidation_text or "غير متصل" in liquidation_text
                    else "neutral"
                ),
            ),
            DetailField(
                "درجة الأدلة",
                (
                    f"{float(description.get('evidence_score') or 0):.0f}/100 — "
                    f"{_evidence_count(available_count)} من أصل "
                    f"{_count_word(total_count)}"
                ),
                ltr_value=True,
                tone=readiness_tone,
            ),
            DetailField("جاهزية الأدلة", readiness, tone=readiness_tone),
            DetailField(
                "مساهمة الأدلة",
                contribution_text,
                tone=readiness_tone,
                multiline=True,
            ),
            DetailField(
                "الأدلة المؤيدة",
                "، ".join(evidence) or "الأدلة غير مكتملة",
                tone="partial" if missing else "neutral",
            ),
            DetailField(
                "الأدلة المعارضة",
                opposing_text,
                tone="partial" if readiness != "مكتملة" else "neutral",
            ),
            DetailField(
                "البيانات الناقصة",
                "، ".join(missing) or "لا توجد بيانات ناقصة",
                tone="missing" if missing else "positive",
            ),
            DetailField("آخر تحديث", _time(state.get("last_update"))),
        ),
        interpretation=interpretation,
        tone="info" if readiness == "مكتملة" else "warning",
        symbol=symbol,
    )
