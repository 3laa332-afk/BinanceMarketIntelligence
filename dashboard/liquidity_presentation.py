from __future__ import annotations

import re
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from math import ceil, log10
from typing import Any

import pandas as pd

STABLE_BASES = {"BUSD", "DAI", "FDUSD", "TUSD", "USDC", "USD1", "USDP"}

MARKET_LABELS = {"spot": "فوري", "futures": "عقود"}
DIRECTION_LABELS = {"above": "أعلى السعر", "below": "أسفل السعر"}
SIDE_LABELS = {"bid": "جدار شراء محتمل", "ask": "جدار بيع محتمل"}
WALL_STATUS_LABELS = {
    "appeared": "ظهر",
    "strengthened": "ازدادت قوته",
    "weakened": "ضعُف",
    "moved": "تحرك",
    "partially_filled": "نُفذ جزئيًا",
    "consumed": "استُهلك",
    "withdrawn": "سُحب",
    "expired": "انتهت متابعته",
    "invalidated": "أُلغي بسبب إعادة المزامنة",
}
LIQUIDITY_HEALTH_LABELS = {
    "healthy": "سليمة",
    "starting": "تجمع العينات",
    "degraded": "متأخرة",
    "stale": "متأخرة",
    "unavailable": "غير متاحة",
}

VACUUM_COLUMNS = [
    "العملة",
    "السوق",
    "موقع المنطقة",
    "بداية المنطقة",
    "نهاية المنطقة",
    "عرض المنطقة",
    "السيولة داخل المنطقة",
    "السيولة المحيطة",
    "نسبة ضعف السيولة",
    "السيولة التقديرية لعبور المنطقة",
    "قوة المنطقة",
    "آخر تحديث",
    "التفسير",
]

WALL_COLUMNS = [
    "العملة",
    "نوع السوق",
    "نوع الجدار",
    "السعر",
    "القيمة",
    "البعد عن السعر الحالي",
    "العمر",
    "الحالة",
    "درجة الأدلة",
    "التفسير",
]


def is_stable_pair(symbol: str) -> bool:
    symbol = str(symbol).upper()
    if not symbol.endswith("USDT"):
        return False
    return symbol.removesuffix("USDT") in STABLE_BASES


def without_stable_pairs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if not is_stable_pair(str(row.get("symbol", "")))]


def format_usdt(value: float | None) -> str:
    if value is None:
        return "غير متاح"
    number = float(value)
    absolute = abs(number)
    if absolute >= 1_000_000:
        return f"{number / 1_000_000:.2f} مليون USDT"
    if absolute >= 1_000:
        return f"{number / 1_000:.2f} ألف USDT"
    return f"{number:.2f} USDT"


def full_usdt(value: float | None) -> str:
    return "غير متاح" if value is None else f"{float(value):,.8f} USDT"


def price_decimals(start: float, end: float, tick_size: float | None = None) -> int:
    values = [abs(value) for value in (start, end) if value]
    magnitude_decimals = max(2, min(12, ceil(-log10(min(values))) + 3)) if values else 2
    if tick_size and tick_size > 0:
        tick = Decimal(str(tick_size)).normalize()
        magnitude_decimals = max(magnitude_decimals, max(0, -tick.as_tuple().exponent))
    for decimals in range(2, 13):
        if f"{start:.{decimals}f}" != f"{end:.{decimals}f}":
            return max(decimals, magnitude_decimals)
    return 12


def format_price_pair(start: float, end: float, tick_size: float | None = None) -> tuple[str, str]:
    decimals = price_decimals(start, end, tick_size)
    return (
        f"{start:.{decimals}f}".rstrip("0").rstrip("."),
        f"{end:.{decimals}f}".rstrip("0").rstrip("."),
    )


def format_price(value: float | None, tick_size: float | None = None) -> str:
    if value is None:
        return "غير متاح"
    number = float(value)
    if tick_size:
        decimals = price_decimals(number, number + float(tick_size), tick_size)
    elif abs(number) >= 1:
        decimals = 8
    elif number:
        decimals = min(12, max(6, ceil(-log10(abs(number))) + 6))
    else:
        decimals = 2
    return f"{number:.{decimals}f}".rstrip("0").rstrip(".")


def weakness_label(ratio: float | None) -> str:
    if ratio is None:
        return "⚪ بيانات ناقصة"
    if ratio <= 0.05:
        return "🔴 ضعيفة جدًا"
    if ratio <= 0.20:
        return "🟡 ضعيفة"
    if ratio <= 0.50:
        return "🔵 متوسطة"
    return "⚪ غير واضحة"


def score_label(score: float | None) -> str:
    if score is None:
        return "غير متاح"
    if score >= 80:
        strength = "منطقة قوية"
    elif score >= 65:
        strength = "منطقة واضحة"
    else:
        strength = "منطقة محدودة"
    return f"{score:.0f}/100 — {strength}"


def age_text(seconds: float | None) -> str:
    if seconds is None:
        return "غير متاح"
    if seconds < 60:
        return f"{seconds:.0f} ثانية"
    return f"{seconds / 60:.1f} دقيقة"


def updated_text(value: Any) -> str:
    if not value:
        return "غير متاح"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return "غير متاح"
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        seconds = max(0.0, (datetime.now(UTC) - value).total_seconds())
        return f"منذ {age_text(seconds)}"
    return "غير متاح"


def vacuum_simple_row(raw: dict[str, Any]) -> dict[str, Any]:
    row = deepcopy(raw)
    inside = _float(row.get("liquidity_inside_usdt"))
    neighboring = _float(row.get("neighboring_liquidity_usdt"))
    ratio = inside / neighboring if inside is not None and neighboring else None
    start = _float(row.get("start_price")) or 0.0
    end = _float(row.get("end_price")) or 0.0
    start_text, end_text = format_price_pair(start, end, _float(row.get("tick_size")))
    symbol = str(row.get("symbol") or "غير متاح")
    location = DIRECTION_LABELS.get(str(row.get("direction")), "غير متاح")
    interpretation = (
        f"توجد منطقة منخفضة السيولة {location} لـ{symbol} بين {start_text} "
        f"و{end_text}. السيولة داخلها {format_usdt(inside)} مقابل "
        f"{format_usdt(neighboring)} حولها، لذلك قد يتحرك السعر خلالها بسرعة "
        "أكبر من المناطق المجاورة. هذه ليست إشارة دخول أو هدفًا سعريًا."
    )
    return {
        "العملة": symbol,
        "السوق": MARKET_LABELS.get(str(row.get("market_type")), "غير متاح"),
        "موقع المنطقة": location,
        "بداية المنطقة": start_text,
        "نهاية المنطقة": end_text,
        "عرض المنطقة": _percent(row.get("width_pct")),
        "السيولة داخل المنطقة": format_usdt(inside),
        "السيولة المحيطة": format_usdt(neighboring),
        "نسبة ضعف السيولة": (
            f"{ratio:.4f} — {weakness_label(ratio)}" if ratio is not None else weakness_label(None)
        ),
        "السيولة التقديرية لعبور المنطقة": format_usdt(_float(row.get("estimated_crossing_cost"))),
        "قوة المنطقة": score_label(_float(row.get("vacuum_score"))),
        "آخر تحديث": updated_text(row.get("detected_at")),
        "التفسير": interpretation,
    }


def wall_simple_row(raw: dict[str, Any]) -> dict[str, Any]:
    row = deepcopy(raw)
    side = str(row.get("side"))
    wall_type = SIDE_LABELS.get(side, "جدار سيولة محتمل")
    symbol = str(row.get("symbol") or "غير متاح")
    status = WALL_STATUS_LABELS.get(str(row.get("status")), "غير متاح")
    notional = _float(row.get("notional_usdt"))
    distance = _float(row.get("distance_pct"))
    lifetime = _float(row.get("lifetime_seconds"))
    interpretation = (
        f"{wall_type} بقيمة {format_usdt(notional)} يقع "
        f"{'أسفل' if side == 'bid' else 'أعلى'} السعر بنسبة "
        f"{abs(distance or 0):.2f}%. بقي ظاهرًا {age_text(lifetime)} وحالته: "
        f"{status}. هذا وصف للسيولة الظاهرة وليس ضمانًا لارتداد السعر."
    )
    return {
        "العملة": symbol,
        "نوع السوق": MARKET_LABELS.get(str(row.get("market_type")), "غير متاح"),
        "نوع الجدار": wall_type,
        "السعر": format_price(_float(row.get("price"))),
        "القيمة": format_usdt(notional),
        "البعد عن السعر الحالي": _percent(distance),
        "العمر": age_text(lifetime),
        "الحالة": status,
        "درجة الأدلة": (
            f"{float(row['confidence']):.0f}/100"
            if row.get("confidence") is not None
            else "غير متاح"
        ),
        "التفسير": interpretation,
    }


def liquidity_health_label(value: Any) -> str:
    return LIQUIDITY_HEALTH_LABELS.get(str(value), "غير متاحة")


def sanitize_text(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    clean = re.sub(r"<[^>]*>", "", value)
    clean = clean.replace("pd-t", "").replace("class=", "")
    return " ".join(clean.split())


def sanitize_dataframe(frame: pd.DataFrame) -> pd.DataFrame:
    clean = frame.copy(deep=True)
    for column in clean.columns:
        clean[column] = clean[column].map(sanitize_text)
        values = clean[column].dropna()
        if any(isinstance(value, str) for value in values) and any(
            not isinstance(value, str) for value in values
        ):
            clean[column] = clean[column].map(lambda value: "" if value is None else str(value))
    clean.columns = [sanitize_text(str(column)) for column in clean.columns]
    return clean


def vacuum_table(rows: list[dict[str, Any]]) -> pd.DataFrame:
    return sanitize_dataframe(
        pd.DataFrame([vacuum_simple_row(row) for row in rows], columns=VACUUM_COLUMNS)
    )


def wall_table(rows: list[dict[str, Any]]) -> pd.DataFrame:
    return sanitize_dataframe(
        pd.DataFrame([wall_simple_row(row) for row in rows], columns=WALL_COLUMNS)
    )


def _float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _percent(value: Any) -> str:
    number = _float(value)
    return "غير متاح" if number is None else f"{number:.4f}%"
