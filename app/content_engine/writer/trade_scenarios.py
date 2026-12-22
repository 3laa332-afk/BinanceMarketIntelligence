from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from math import isclose, isfinite

SCENARIO_WARNING = (
    "سيناريو آلي مشروط وليس أمرًا بالتنفيذ أو ضمانًا للنتيجة. راجع حداثة السوق "
    "ومخاطره قبل أي قرار؛ لا يحدد حجم مركز أو رافعة وقد لا يناسب وضعك."
)
MINIMUM_CLOSED_CANDLES = 21
MAX_CANDLE_AGE = timedelta(seconds=120)


def _datetime(value: str | datetime | None) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def format_price(value: float) -> str:
    return format(Decimal(str(value)).normalize(), "f")


def price_tokens(scenario: dict | None) -> list[str]:
    if not scenario:
        return []
    return [
        format_price(float(scenario[key]))
        for key in ("entry_trigger", "stop_loss", "take_profit_1", "take_profit_2")
    ]


def coin_tag(scenario: dict | None) -> str:
    if not isinstance(scenario, dict):
        return ""
    symbol = str(scenario.get("symbol") or "").strip().upper()
    if not symbol:
        return ""
    return f"${symbol.removesuffix('USDT')}"


def is_valid_trade_scenario(
    scenario: dict | None,
    *,
    symbol: str | None = None,
    market: str | None = None,
    event_id: str | None = None,
) -> bool:
    if not isinstance(scenario, dict) or scenario.get("market") not in {"spot", "futures"}:
        return False
    if symbol and str(scenario.get("symbol") or "").upper() != symbol.upper():
        return False
    if market and scenario.get("market") != market:
        return False
    if event_id and scenario.get("event_id") != event_id:
        return False
    direction = scenario.get("direction")
    if direction not in {"bullish", "bearish"}:
        return False
    if scenario["market"] == "spot" and direction == "bearish":
        return False
    try:
        entry, stop, target_1, target_2 = (
            float(scenario[key])
            for key in ("entry_trigger", "stop_loss", "take_profit_1", "take_profit_2")
        )
    except (KeyError, TypeError, ValueError):
        return False
    if not all(isfinite(value) and value > 0 for value in (entry, stop, target_1, target_2)):
        return False
    risk = abs(entry - stop)
    if risk <= 0:
        return False
    if direction == "bullish":
        valid_levels = stop < entry < target_1 < target_2
        valid_side = scenario.get("side") == "شراء"
    else:
        valid_levels = target_2 < target_1 < entry < stop
        valid_side = scenario.get("side") == "بيع على المكشوف"
    generated_at = _datetime(scenario.get("generated_at"))
    expires_at = _datetime(scenario.get("expires_at"))
    source_time = _datetime(scenario.get("source_candle_close_time"))
    return (
        valid_levels
        and valid_side
        and isclose(abs(target_1 - entry) / risk, 1.5, rel_tol=1e-8)
        and isclose(abs(target_2 - entry) / risk, 2.5, rel_tol=1e-8)
        and bool(scenario.get("entry_condition"))
        and bool(scenario.get("invalidation"))
        and scenario.get("source") == "Binance closed one-minute candles"
        and generated_at is not None
        and expires_at is not None
        and source_time is not None
        and generated_at <= expires_at <= generated_at + timedelta(minutes=5)
        and generated_at - MAX_CANDLE_AGE <= source_time <= generated_at + timedelta(seconds=30)
    )


class TradeScenarioBuilder:
    def build(
        self,
        *,
        symbol: str,
        market: str,
        direction: str,
        candles: list[dict],
        now: datetime | None = None,
    ) -> dict | None:
        if market not in {"spot", "futures"} or direction not in {"bullish", "bearish"}:
            return None
        if market == "spot" and direction == "bearish":
            return None

        current_time = now or datetime.now(UTC)
        current_time = current_time.replace(tzinfo=UTC) if current_time.tzinfo is None else current_time.astimezone(UTC)
        by_open_time: dict[datetime, dict] = {}
        for row in candles:
            if (
                str(row.get("symbol") or "").upper() != symbol.upper()
                or row.get("market_type") != market
                or row.get("interval") != "1m"
                or row.get("closed") is not True
            ):
                continue
            opened = _datetime(row.get("open_time"))
            closed = _datetime(row.get("close_time"))
            if opened is None or closed is None or closed > current_time + timedelta(seconds=30):
                continue
            values = {}
            try:
                values = {
                    key: float(row[key])
                    for key in ("high", "low", "close")
                }
            except (KeyError, TypeError, ValueError):
                continue
            high, low, close = values["high"], values["low"], values["close"]
            if (
                not all(isfinite(value) and value > 0 for value in values.values())
                or high < max(low, close)
                or low > min(high, close)
            ):
                continue
            by_open_time[opened] = {
                **values,
                "open_time": opened,
                "close_time": closed,
            }

        history = sorted(by_open_time.values(), key=lambda candle: candle["open_time"])
        if len(history) < MINIMUM_CLOSED_CANDLES:
            return None
        history = history[-MINIMUM_CLOSED_CANDLES:]
        latest = history[-1]
        if current_time - latest["close_time"] > MAX_CANDLE_AGE:
            return None
        if any(
            (later["open_time"] - earlier["open_time"]).total_seconds() != 60
            for earlier, later in pairwise(history)
        ):
            return None

        previous = history[:-1]
        resistance = max(candle["high"] for candle in previous[-20:])
        support = min(candle["low"] for candle in previous[-20:])
        true_ranges = []
        prior_close = history[0]["close"]
        for candle in history[1:]:
            true_ranges.append(
                max(
                    candle["high"] - candle["low"],
                    abs(candle["high"] - prior_close),
                    abs(candle["low"] - prior_close),
                )
            )
            prior_close = candle["close"]
        atr = sum(true_ranges[-14:]) / min(14, len(true_ranges[-14:]))
        if not isfinite(atr) or atr <= 0:
            return None

        buffer = atr * 0.1
        if direction == "bullish":
            entry = resistance + buffer
            stop = resistance - atr * 0.5
            if previous[-1]["close"] >= entry or not entry < latest["close"]:
                return None
            side = "شراء"
            entry_condition = f"إغلاق شمعة دقيقة فوق {format_price(entry)} ثم ثبات السعر فوق المستوى"
        else:
            entry = support - buffer
            stop = support + atr * 0.5
            if previous[-1]["close"] <= entry or not latest["close"] < entry:
                return None
            side = "بيع على المكشوف"
            entry_condition = f"إغلاق شمعة دقيقة تحت {format_price(entry)} ثم ثبات السعر دون المستوى"

        risk = abs(entry - stop)
        if risk <= 0:
            return None
        target_1 = entry + risk * 1.5 if direction == "bullish" else entry - risk * 1.5
        target_2 = entry + risk * 2.5 if direction == "bullish" else entry - risk * 2.5
        if direction == "bullish" and latest["close"] >= target_1:
            return None
        if direction == "bearish" and latest["close"] <= target_1:
            return None

        return {
            "symbol": symbol.upper(),
            "market": market,
            "direction": direction,
            "side": side,
            "entry_trigger": entry,
            "stop_loss": stop,
            "take_profit_1": target_1,
            "take_profit_2": target_2,
            "entry_condition": entry_condition,
            "invalidation": (
                f"إغلاق شمعة دقيقة {'دون' if direction == 'bullish' else 'فوق'} "
                f"{format_price(stop)}"
            ),
            "source": "Binance closed one-minute candles",
            "source_candle_close_time": latest["close_time"].isoformat(),
            "generated_at": current_time.isoformat(),
            "expires_at": (current_time + timedelta(minutes=5)).isoformat(),
            "method": "20-candle breakout; 14-period ATR; targets at 1.5R and 2.5R",
        }


def render_trade_scenario(scenario: dict) -> str:
    if not is_valid_trade_scenario(scenario):
        raise ValueError("trade_scenario_invalid")
    market_label = "السوق الفوري" if scenario["market"] == "spot" else "العقود الآجلة"
    symbol_tag = coin_tag(scenario)
    return "\n".join(
        (
            "سيناريو صفقة مقترح للمراجعة — غير منشور تلقائيًا",
            f"علامة العملة القابلة للنقر: {symbol_tag}",
            f"السوق: {market_label} | الاتجاه المرصود: {scenario['side']}",
            f"شرط الدخول: {scenario['entry_condition']}.",
            f"مستوى الإبطال/وقف الخسارة المقترح: {format_price(scenario['stop_loss'])} USDT.",
            (
                f"جني الأرباح المقترح: {format_price(scenario['take_profit_1'])} ثم "
                f"{format_price(scenario['take_profit_2'])} USDT."
            ),
            f"إبطال السيناريو: {scenario['invalidation']}.",
            f"مبني على أحدث شمعة دقيقة مغلقة من {scenario['source']}، وصلاحيته خمس دقائق.",
            SCENARIO_WARNING,
        )
    )
