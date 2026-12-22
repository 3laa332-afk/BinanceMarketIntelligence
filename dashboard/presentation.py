from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

FIELD_LABELS = {
    "market_type": "نوع السوق",
    "symbol": "العملة",
    "monitoring_score": "درجة النشاط",
    "rank": "الترتيب",
    "quote_volume": "حجم التداول 24 ساعة",
    "price_change_pct": "تغير السعر 24 ساعة",
    "spread_bps": "فارق الشراء والبيع",
    "price": "السعر الحالي",
    "delta": "ضغط الصفقات الحالي",
    "cvd": "الضغط التراكمي",
    "trade_rate": "سرعة الصفقات",
    "imbalance": "اختلال دفتر الأوامر",
    "open_interest": "الفائدة المفتوحة",
    "funding_rate": "معدل التمويل",
    "regime": "حالة السوق",
    "monitoring_tier": "مستوى المراقبة",
    "selection_reasons": "سبب الاختيار",
    "price_source": "مصدر السعر",
}

VALUE_LABELS = {
    "spot": "فوري",
    "futures": "عقود",
    "light": "مراقبة أساسية",
    "deep": "تحليل عميق",
    "advanced": "تحليل متقدم",
    "trend_up": "اتجاه صاعد",
    "trend_down": "اتجاه هابط",
    "range": "تذبذب جانبي",
    "compression": "انضغاط سعري",
    "expansion": "توسع في الحركة",
    "high_volatility": "تذبذب مرتفع",
    "low_volatility": "تذبذب منخفض",
}


def available(value: Any, fallback: str = "غير متاح") -> Any:
    return fallback if value is None or value == "" else value


def translate_value(value: Any) -> str:
    if value is None or value == "":
        return "غير متاح"
    return VALUE_LABELS.get(str(value), f"غير مصنفة ({value})")


def classify_price(value: float | None) -> tuple[str, str]:
    if value is None:
        return "غير متاح", "gray"
    if value > 3:
        return "ارتفاع قوي", "green-strong"
    if value >= 0:
        return "ارتفاع محدود", "green-soft"
    if value >= -3:
        return "انخفاض محدود", "red-soft"
    return "انخفاض قوي", "red-strong"


def classify_activity(value: float | None) -> tuple[str, str]:
    if value is None:
        return "غير متاح", "gray"
    if value >= 80:
        return "نشاط مرتفع جدًا", "purple-strong"
    if value >= 60:
        return "نشاط مرتفع", "purple"
    if value >= 40:
        return "نشاط متوسط", "blue"
    if value >= 20:
        return "نشاط ضعيف", "blue-soft"
    return "نشاط منخفض جدًا", "gray"


def classify_spread(value: float | None) -> tuple[str, str]:
    if value is None:
        return "غير متاحة", "gray"
    if value < 2:
        return "ممتازة", "green-strong"
    if value < 5:
        return "جيدة", "green-soft"
    if value < 10:
        return "متوسطة", "amber"
    return "ضعيفة أو انزلاق مرتفع", "red-strong"


def classify_queue(size: int, capacity: int) -> dict[str, Any]:
    ratio = size / capacity if capacity > 0 else 0.0
    if ratio < 0.33:
        label, color = "طبيعي", "green-strong"
    elif ratio < 0.67:
        label, color = "ضغط متوسط", "amber"
    elif ratio < 0.85:
        label, color = "ضغط مرتفع", "orange"
    else:
        label, color = "خطر فقد بيانات", "red-strong"
    return {"ratio": ratio, "percent": ratio * 100, "label": label, "color": color}


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def data_age_seconds(row: dict[str, Any], now: datetime | None = None) -> float | None:
    stamp = parse_time(row.get("last_update") or row.get("receive_time"))
    if stamp is None:
        return None
    return max(0.0, ((now or datetime.now(UTC)) - stamp).total_seconds())


def format_age(seconds: float | None) -> str:
    if seconds is None:
        return "غير متاح"
    if seconds < 60:
        return f"منذ {int(seconds)} ثانية"
    if seconds < 3600:
        return f"منذ {int(seconds // 60)} دقيقة"
    return f"منذ {int(seconds // 3600)} ساعة"


def format_compact(value: float | None) -> str:
    if value is None:
        return "غير متاح"
    magnitude = abs(value)
    for divisor, suffix in ((1e9, " مليار"), (1e6, " مليون"), (1e3, " ألف")):
        if magnitude >= divisor:
            return f"{value / divisor:,.2f}{suffix}"
    return f"{value:,.2f}"


def format_price(value: float | None) -> str:
    if value is None:
        return "غير متاح"
    decimals = 2 if abs(value) >= 100 else 4 if abs(value) >= 1 else 8
    return f"{value:,.{decimals}f}"


def format_signed(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "غير متاح"
    return f"{value:+,.2f}{suffix}"


def market_pressure(row: dict[str, Any], fresh: bool) -> str:
    if not fresh or not row.get("trade_rate_ready", False):
        return "غير متاح — نافذة الصفقات غير مكتملة"
    delta = row.get("delta")
    if delta is None:
        return "غير متاح"
    if delta > 0:
        return "يميل إلى الشراء"
    if delta < 0:
        return "يميل إلى البيع"
    return "متوازن"


def movement_type(row: dict[str, Any]) -> str:
    change = row.get("price_change_pct")
    volume = row.get("quote_volume")
    if change is None:
        return "بيانات غير كافية"
    if change >= 3:
        return "صعود نشط"
    if change <= -3:
        return "هبوط نشط"
    if abs(change) >= 1.5:
        return "حركة قوية متذبذبة"
    if volume and volume >= 10_000_000:
        return "حجم مرتفع دون اتجاه واضح"
    return "نشاط طبيعي"


def caution_level(row: dict[str, Any], websocket_live: bool, fresh: bool) -> str:
    risk = 0
    change = abs(float(row.get("price_change_pct") or 0))
    spread = row.get("spread_bps")
    if change >= 10:
        risk += 2
    elif change >= 3:
        risk += 1
    if spread is not None and spread >= 10:
        risk += 2
    elif spread is not None and spread >= 5:
        risk += 1
    if not fresh:
        risk += 2
    if not websocket_live:
        risk += 1
    delta = row.get("delta")
    change_raw = row.get("price_change_pct")
    if delta is not None and change_raw is not None and delta * change_raw < 0:
        risk += 1
    return ("منخفض", "متوسط", "مرتفع", "شديد")[min(3, risk)]


def connection_state(health: dict[str, Any]) -> dict[str, str]:
    status = health.get("status", "starting")
    mapping = {
        "healthy": ("متصل", "green-strong", "النظام متصل ويستقبل بيانات Binance لحظيًا."),
        "degraded": (
            "اتصال جزئي",
            "amber",
            "بعض مصادر البيانات متوقفة أو متأخرة؛ استخدم النتائج بحذر.",
        ),
        "unavailable": (
            "غير متصل",
            "red-strong",
            (
                "البيانات اللحظية غير متصلة حاليًا. التصنيفات قد تعتمد على آخر بيانات REST "
                "متاحة، فلا تعتمد عليها كحالة سوق لحظية."
            ),
        ),
        "starting": ("جاري البدء", "gray", "النظام يبدأ ويجمع العينات الأولى."),
    }
    label, color, message = mapping.get(status, mapping["starting"])
    return {"label": label, "color": color, "message": message}


@lru_cache(maxsize=4096)
def _summary_cached(
    symbol: str,
    change: float | None,
    activity: float | None,
    spread: float | None,
    pressure: str,
    websocket_live: bool,
    fresh: bool,
) -> str:
    activity_label = classify_activity(activity)[0]
    liquidity = classify_spread(spread)[0]
    if change is None:
        text = f"{symbol} تحت {activity_label}، لكن اتجاه 24 ساعة غير متاح."
    elif change >= 10:
        text = (
            f"{symbol} ارتفعت {abs(change):.1f}% مع {activity_label}. الحركة ممتدة، "
            "لذلك ترتفع مخاطرة مطاردة السعر."
        )
    elif change <= -10:
        text = (
            f"{symbol} تحت {activity_label} مع هبوط بنسبة {abs(change):.1f}%. "
            "ظهورها في القائمة لا يعني أنها فرصة شراء."
        )
    elif abs(change) < 1:
        text = f"{symbol} تتحرك ضمن نطاق ضيق، والسيولة {liquidity}، وضغط السوق {pressure}."
    else:
        direction = "ارتفعت" if change > 0 else "انخفضت"
        text = (
            f"{symbol} {direction} بنسبة {abs(change):.1f}% مع {activity_label} "
            f"وسيولة {liquidity}. ضغط السوق {pressure}."
        )
    if not websocket_live or not fresh:
        text += " التحليل اللحظي غير مكتمل بسبب انقطاع التدفق الحي أو تأخر البيانات."
    return text


def present_row(
    row: dict[str, Any], websocket_live: bool, stale_after_seconds: int = 30
) -> dict[str, Any]:
    raw = dict(row)
    age = data_age_seconds(raw)
    fresh = age is not None and age <= stale_after_seconds
    pressure = market_pressure(raw, fresh)
    score = raw.get("monitoring_score")
    change = raw.get("price_change_pct")
    spread = raw.get("spread_bps")
    activity = classify_activity(score)[0]
    liquidity = classify_spread(spread)[0]
    caution = caution_level(raw, websocket_live, fresh)
    summary = _summary_cached(
        str(raw.get("symbol", "العملة")),
        change,
        score,
        spread,
        pressure,
        websocket_live,
        fresh,
    )
    return {
        "العملة": available(raw.get("symbol")),
        "نوع السوق": translate_value(raw.get("market_type")),
        "السعر": format_price(raw.get("price")),
        "اتجاه 24 ساعة": (
            f"{format_signed(change, '%')} — {classify_price(change)[0]}"
            if change is not None
            else "غير متاح"
        ),
        "النشاط": (f"{float(score):.1f} — {activity}" if score is not None else "غير متاح"),
        "ضغط السوق": pressure,
        "السيولة": (
            f"{float(spread):.2f} bps ({float(spread) / 100:.4f}%) — {liquidity}"
            if spread is not None
            else "غير متاحة"
        ),
        "حالة السوق": movement_type(raw),
        "مستوى الحذر": caution,
        "آخر تحديث": format_age(age),
        "التفسير": summary,
        "مثبتة": "★ نعم" if raw.get("pinned") else "لا",
        "_raw": raw,
    }
