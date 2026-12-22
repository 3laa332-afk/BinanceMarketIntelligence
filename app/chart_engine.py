from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont

from app.content_engine.config import ContentEngineConfig
from app.content_engine.event_scorer import EventScorer
from app.content_engine.models import (
    CHART_DRAFT_MIN_CONFIDENCE,
    EventType,
    EvidenceItem,
    MarketContentEvent,
)

log = logging.getLogger(__name__)


INTERVALS = {"15m", "1h", "4h", "1d", "1w"}
INTERVAL_SECONDS = {"15m": 900, "1h": 3600, "4h": 14_400, "1d": 86_400, "1w": 604_800}
MAX_CANDLES = 500
MIN_CANDLES = 210


def _ema(values: list[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    current = sum(values[:period]) / period
    result[period - 1] = current
    alpha = 2 / (period + 1)
    for index in range(period, len(values)):
        current = alpha * values[index] + (1 - alpha) * current
        result[index] = current
    return result


def _rsi(values: list[float], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return result
    gains = [max(values[i] - values[i - 1], 0.0) for i in range(1, len(values))]
    losses = [max(values[i - 1] - values[i], 0.0) for i in range(1, len(values))]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def value(gain: float, loss: float) -> float:
        if loss == 0:
            return 100.0 if gain else 50.0
        return 100 - 100 / (1 + gain / loss)

    result[period] = value(avg_gain, avg_loss)
    for index in range(period + 1, len(values)):
        avg_gain = (avg_gain * (period - 1) + gains[index - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[index - 1]) / period
        result[index] = value(avg_gain, avg_loss)
    return result


def _atr(candles: list[dict[str, Any]], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(candles)
    true_ranges: list[float] = []
    for index, candle in enumerate(candles):
        previous_close = candles[index - 1]["close"] if index > 0 else candle["close"]
        true_ranges.append(
            max(
                candle["high"] - candle["low"],
                abs(candle["high"] - previous_close),
                abs(candle["low"] - previous_close),
            )
        )
    if len(candles) < period:
        return result
    current = sum(true_ranges[:period]) / period
    result[period - 1] = current
    alpha = 2 / (period + 1)
    for index in range(period, len(candles)):
        current = alpha * candles[index]["close"] + (1 - alpha) * current
        result[index] = current
    return result


def _levels(candles: list[dict[str, Any]], last_price: float) -> dict[str, float | None]:
    # Three-candle local pivots clustered within 0.2%; no round-number levels.
    if not candles:
        return {"support": None, "resistance": None}
    recent = candles[-120:]
    pivots: list[tuple[str, float]] = []
    for index in range(1, len(recent) - 1):
        previous, current, following = recent[index - 1 : index + 2]
        if current["low"] < previous["low"] and current["low"] <= following["low"]:
            pivots.append(("support", current["low"]))
        if current["high"] > previous["high"] and current["high"] >= following["high"]:
            pivots.append(("resistance", current["high"]))
    supports = [value for kind, value in pivots if kind == "support" and value < last_price]
    resistances = [value for kind, value in pivots if kind == "resistance" and value > last_price]
    support = max(supports) if supports else None
    resistance = min(resistances) if resistances else None
    return {"support": support, "resistance": resistance}


def _advanced_structure(candles: list[dict[str, Any]]) -> dict[str, Any]:
    """Rule-based structure features; every label carries its measurable basis."""
    if len(candles) < 20:
        return {"status": "insufficient_data"}
    highs, lows = [], []
    for i in range(2, len(candles) - 2):
        window = candles[i - 2:i + 3]
        if candles[i]["high"] == max(x["high"] for x in window):
            highs.append((i, candles[i]["high"]))
        if candles[i]["low"] == min(x["low"] for x in window):
            lows.append((i, candles[i]["low"]))
    close = candles[-1]["close"]
    atr_series = _atr(candles)
    atr = atr_series[-1] or close * 0.005
    last = candles[-1]
    prev = candles[-2]

    def line(points):
        if len(points) < 2:
            return None
        (x1, y1), (x2, y2) = points[-2:]
        if x2 == x1:
            return None
        slope = (y2 - y1) / (x2 - x1)
        projected = y2 + slope * (len(candles) - 1 - x2)
        return {"from_index": x1, "from_price": y1, "to_index": x2,
                "to_price": y2, "slope_per_candle": slope,
                "projected_price": projected,
                "basis": "least assumption: line through the last two confirmed 5-candle pivots"}

    def clusters(points):
        groups: list[list[tuple[int, float]]] = []
        for point in points:
            match = next((g for g in groups if abs(point[1] - sum(x[1] for x in g) / len(g)) <= atr * 0.15), None)
            if match is None:
                groups.append([point])
            else:
                match.append(point)
        return [{"price": sum(x[1] for x in group) / len(group), "touches": len(group),
                 "first_index": group[0][0], "last_index": group[-1][0],
                 "basis": "confirmed pivots within 0.15 ATR"}
                for group in groups if len(group) >= 2]

    high_clusters, low_clusters = clusters(highs), clusters(lows)
    for cluster in high_clusters:
        cluster.update(direction="high_sweep", kind="high")
    for cluster in low_clusters:
        cluster.update(direction="low_sweep", kind="low")
    high_sweeps = [x for x in high_clusters if prev["high"] <= x["price"] < last["high"] and close < x["price"]]
    low_sweeps = [x for x in low_clusters if prev["low"] >= x["price"] > last["low"] and close > x["price"]]
    pivot_highs, pivot_lows = highs[-4:], lows[-4:]
    hh = len(pivot_highs) >= 2 and pivot_highs[-1][1] > pivot_highs[-2][1]
    lh = len(pivot_highs) >= 2 and pivot_highs[-1][1] < pivot_highs[-2][1]
    hl = len(pivot_lows) >= 2 and pivot_lows[-1][1] > pivot_lows[-2][1]
    ll = len(pivot_lows) >= 2 and pivot_lows[-1][1] < pivot_lows[-2][1]
    structure = "bullish" if hh and hl else "bearish" if lh and ll else "mixed_or_transitioning"
    last_swing_high = pivot_highs[-1][1] if pivot_highs else None
    last_swing_low = pivot_lows[-1][1] if pivot_lows else None
    broken_up = last_swing_high is not None and close > last_swing_high and prev["close"] <= last_swing_high
    broken_down = last_swing_low is not None and close < last_swing_low and prev["close"] >= last_swing_low
    trendline_break = None
    up_line, down_line = line(lows), line(highs)
    if up_line and prev["close"] >= up_line["projected_price"] and close < up_line["projected_price"]:
        trendline_break = "downward"
    elif down_line and prev["close"] <= down_line["projected_price"] and close > down_line["projected_price"]:
        trendline_break = "upward"
    false_break = None
    recent_swing_highs = [x[1] for x in highs[-5:]]
    recent_swing_lows = [x[1] for x in lows[-5:]]
    if recent_swing_highs and last["high"] > max(recent_swing_highs) and close < max(recent_swing_highs):
        false_break = {"direction": "up", "basis": "last candle high breached prior five confirmed swing highs and closed back below"}
    elif recent_swing_lows and last["low"] < min(recent_swing_lows) and close > min(recent_swing_lows):
        false_break = {"direction": "down", "basis": "last candle low breached prior five confirmed swing lows and closed back above"}

    # Impulse zones: last opposing candle before a >=1.5 ATR move in 3 candles.
    zones = []
    for i in range(max(0, len(candles) - 80), len(candles) - 3):
        origin = candles[i]
        move = candles[i + 3]["close"] - origin["close"]
        if abs(move) < 1.5 * atr:
            continue
        following = candles[i + 1:i + 4]
        if move > 0 and origin["close"] < origin["open"] and all(x["close"] >= x["open"] for x in following):
            zones.append({"type": "demand", "low": origin["low"], "high": origin["high"], "origin_index": i,
                          "impulse_atr": round(move / atr, 2), "basis": "bearish origin candle followed by 3-candle bullish move >=1.5 ATR"})
        elif move < 0 and origin["close"] > origin["open"] and all(x["close"] <= x["open"] for x in following):
            zones.append({"type": "supply", "low": origin["low"], "high": origin["high"], "origin_index": i,
                          "impulse_atr": round(abs(move) / atr, 2), "basis": "bullish origin candle followed by 3-candle bearish move >=1.5 ATR"})
    zones = [z for z in zones if z["origin_index"] >= len(candles) - 80]
    active_zones = [z for z in zones if z["low"] - atr * 0.1 <= close <= z["high"] + atr * 0.1]

    # Visible range volume profile (quote volume distributed evenly across each candle's range).
    lookback = candles[-100:]
    low_range = min(x["low"] for x in lookback); high_range = max(x["high"] for x in lookback)
    bucket_count = 24; step = max((high_range - low_range) / bucket_count, 1e-12)
    profile = [0.0] * bucket_count
    for candle in lookback:
        start = max(0, min(bucket_count - 1, int((candle["low"] - low_range) / step)))
        end = max(start, min(bucket_count - 1, int((candle["high"] - low_range) / step)))
        allocation = candle["quote_volume"] / (end - start + 1)
        for bucket in range(start, end + 1):
            profile[bucket] += allocation
    poc = max(range(bucket_count), key=profile.__getitem__)
    ranked = sorted(range(bucket_count), key=profile.__getitem__, reverse=True)
    value_area = set()
    total_profile = sum(profile); accumulated = 0.0
    for index in ranked:
        value_area.add(index); accumulated += profile[index]
        if accumulated >= total_profile * 0.70:
            break
    profile_rows = [{"low": low_range + i * step, "high": low_range + (i + 1) * step,
                     "quote_volume": value, "in_value_area": i in value_area} for i, value in enumerate(profile)]

    recent = candles[-20:]
    range_pct = (max(x["high"] for x in recent) - min(x["low"] for x in recent)) / close
    avg_qv = sum(x["quote_volume"] for x in candles[-60:-20]) / max(1, len(candles[-60:-20]))
    recent_qv = sum(x["quote_volume"] for x in recent) / len(recent)
    net_move = (recent[-1]["close"] - recent[0]["open"]) / recent[0]["open"]
    if range_pct <= 0.06 and recent_qv <= avg_qv * 0.85:
        phase = "accumulation_candidate" if net_move >= 0 else "distribution_candidate"
        phase_basis = "20-candle range <=6% and mean quote volume <=85% of prior 40-candle mean; direction is descriptive, not intent"
    else:
        phase, phase_basis = "unclassified", "range/volume thresholds not met"
    return {
        "status": "calculated", "trendlines": {"support": up_line, "resistance": down_line},
        "supply_demand_zones": active_zones, "recent_impulse_zones": zones[-12:],
        "liquidity_pools": {"above": [x for x in high_clusters if x["price"] > close],
                             "below": [x for x in low_clusters if x["price"] < close]},
        "liquidity_sweeps": ([{"direction": "high_sweep", **x, "basis": "high traded above a >=2-touch pivot pool and candle closed below it"} for x in high_sweeps]
                             + [{"direction": "low_sweep", **x, "basis": "low traded below a >=2-touch pivot pool and candle closed above it"} for x in low_sweeps]),
        "stop_hunt_candidates": [{"direction": x["direction"], "price": x["price"],
                                   "touches": x["touches"],
                                   "basis": "confirmed pivot pool swept by the last candle and reclaimed"}
                                  for x in ([*high_sweeps, *low_sweeps])],
        "breakout": {"up": bool(broken_up), "down": bool(broken_down),
                     "false_breakout": false_break, "trendline_break": trendline_break},
        "market_structure": {"direction": structure, "higher_high": bool(hh), "higher_low": bool(hl),
                             "lower_high": bool(lh), "lower_low": bool(ll),
                             "bos": "bullish" if broken_up and structure == "bullish" else "bearish" if broken_down and structure == "bearish" else None,
                             "choch": "bullish" if broken_up and structure == "bearish" else "bearish" if broken_down and structure == "bullish" else None,
                             "last_swing_high": last_swing_high, "last_swing_low": last_swing_low},
        "volume_profile": {"lookback_candles": len(lookback), "method": "quote volume evenly allocated across candle low-high bins; approximation",
                            "point_of_control": (low_range + (poc + 0.5) * step), "bins": profile_rows},
        "range_phase": {"classification": phase, "basis": phase_basis, "range_pct": range_pct,
                        "relative_quote_volume": (recent_qv / avg_qv if avg_qv else None)},
    }


def _timeframe_trend(raw_rows: list[list[Any]], interval: str, now: datetime) -> dict[str, Any]:
    """Derive only EMA alignment and close placement for cross-frame confirmation."""
    now_ms = int(now.timestamp() * 1000)
    rows = []
    for row in raw_rows:
        if len(row) < 7 or int(row[6]) >= now_ms:
            continue
        rows.append({"open_time_ms": int(row[0]), "close_time_ms": int(row[6]),
                     "open": float(row[1]), "high": float(row[2]), "low": float(row[3]),
                     "close": float(row[4]), "volume": float(row[5]),
                     "quote_volume": float(row[7]) if len(row) > 7 else 0.0})
    rows.sort(key=lambda x: x["open_time_ms"])
    closes = [x["close"] for x in rows]
    emas = [_ema(closes, n)[-1] if closes else None for n in (20, 50, 200)]
    close = closes[-1] if closes else None
    direction = ("bullish" if all(x is not None for x in emas) and emas[0] > emas[1] > emas[2] and close > emas[0]
                 else "bearish" if all(x is not None for x in emas) and emas[0] < emas[1] < emas[2] and close < emas[0]
                 else "mixed")
    latest_close_time = (
        datetime.fromtimestamp(rows[-1]["close_time_ms"] / 1000, UTC) if rows else None
    )
    age_seconds = (
        max(0.0, (now - latest_close_time).total_seconds()) if latest_close_time else None
    )
    stale = age_seconds is None or age_seconds > INTERVAL_SECONDS[interval] * 2
    return {"interval": interval, "trend": "unavailable" if stale else direction,
            "data_freshness": "stale" if stale else "fresh",
            "age_seconds": round(age_seconds, 2) if age_seconds is not None else None,
            "last_close_time": latest_close_time.isoformat() if latest_close_time else None,
            "last_close": close,
            "closed_candle_count": len(rows), "ema20": emas[0], "ema50": emas[1], "ema200": emas[2],
            "basis": "EMA20/50/200 ordering plus last closed candle relative to EMA20"}


def add_signal_strength(report: dict[str, Any]) -> None:
    signal = report.get("signal", {"status": "no_signal", "direction": "", "reasons": []})
    advanced = report.get("advanced", {})
    structure = advanced.get("market_structure", {})
    direction = signal.get("direction", "")
    checks = [
        (report.get("trend", "") == direction, "base timeframe trend aligns"),
        (structure.get("direction") == direction, "swing structure aligns"),
        (bool(advanced.get("breakout", {}).get("up") if direction == "bullish" else advanced.get("breakout", {}).get("down")), "closed-candle structure break aligns"),
        (bool(advanced.get("liquidity_sweeps")), "recent confirmed liquidity sweep exists"),
        (bool(advanced.get("supply_demand_zones")), "price is inside an active impulse-origin zone"),
        (report.get("indicators", {}).get("volume_ratio_20") is not None and report["indicators"]["volume_ratio_20"] >= 1.2, "relative quote volume >=1.2x"),
    ]
    matched = [description for passed, description in checks if passed]
    score = round(100 * len(matched) / len(checks))
    signal["strength"] = score if signal.get("status") == "confirmed" else min(score, 69)
    signal["strength_evidence"] = [{"rule": description, "passed": passed} for passed, description in checks]
    signal["strength_scale"] = "share of six explicit technical checks; not a probability"
    if signal.get("status") == "confirmed":
        signal["reasons"].extend(f"Strength check: {reason}." for reason in matched)


def analyze_klines(
    raw_rows: list[list[Any]], *, symbol: str, market_type: str, interval: str,
    fetched_at: datetime | None = None,
) -> dict[str, Any]:
    if interval not in INTERVALS:
        raise ValueError("interval_invalid")
    if len(raw_rows) > MAX_CANDLES:
        raw_rows = raw_rows[-MAX_CANDLES:]
    now_ms = int((fetched_at or datetime.now(UTC)).timestamp() * 1000)
    candles = []
    seen: set[int] = set()
    for row in raw_rows:
        if not isinstance(row, (list, tuple)) or len(row) < 11:
            raise ValueError("kline_shape_invalid")
        open_ms = int(row[0])
        if open_ms in seen:
            continue
        seen.add(open_ms)
        candle = {
            "open_time_ms": open_ms,
            "close_time_ms": int(row[6]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
            "quote_volume": float(row[7]),
        }
        values = [candle[key] for key in ("open", "high", "low", "close", "volume", "quote_volume")]
        if not all(math.isfinite(value) and value >= 0 for value in values):
            raise ValueError("kline_value_invalid")
        if candle["low"] <= 0 or candle["high"] < max(candle["open"], candle["close"]):
            raise ValueError("kline_ohlc_invalid")
        if candle["low"] > min(candle["open"], candle["close"]):
            raise ValueError("kline_ohlc_invalid")
        # Incomplete candles are omitted from all calculations and signals.
        if candle["close_time_ms"] >= now_ms:
            continue
        candles.append(candle)
    candles.sort(key=lambda item: item["open_time_ms"])
    if len(candles) < MIN_CANDLES:
        raise ValueError("insufficient_closed_klines")

    closes = [item["close"] for item in candles]
    volumes = [item["quote_volume"] for item in candles]
    ema20, ema50, ema200 = (_ema(closes, n) for n in (20, 50, 200))
    rsi = _rsi(closes)
    atr = _atr(candles)
    macd = [
        (short - long) if short is not None and long is not None else None
        for short, long in zip(_ema(closes, 12), _ema(closes, 26))
    ]
    macd_signal: list[float | None] = [None] * len(macd)
    macd_start = next((index for index, value in enumerate(macd) if value is not None), len(macd))
    if len(macd) - macd_start >= 9:
        signal_values = _ema([value for value in macd[macd_start:] if value is not None], 9)
        macd_signal[macd_start:] = signal_values
    macd_hist = [
        (line - signal) if line is not None and signal is not None else None
        for line, signal in zip(macd, macd_signal)
    ]
    typical = [(x["high"] + x["low"] + x["close"]) / 3 for x in candles]
    cumulative_volume = 0.0
    cumulative_value = 0.0
    vwap: list[float | None] = []
    for candle, price in zip(candles, typical):
        cumulative_volume += candle["volume"]
        cumulative_value += price * candle["volume"]
        vwap.append(cumulative_value / cumulative_volume if cumulative_volume else None)

    last = len(candles) - 1
    close = closes[last]
    latest_candle_time = datetime.fromtimestamp(candles[last]["close_time_ms"] / 1000, UTC)
    maximum_age_seconds = INTERVAL_SECONDS[interval] * 2
    candle_age_seconds = max(0.0, ((fetched_at or datetime.now(UTC)) - latest_candle_time).total_seconds())
    data_freshness = {
        "status": "stale" if candle_age_seconds > maximum_age_seconds else "fresh",
        "age_seconds": round(candle_age_seconds, 2),
        "maximum_age_seconds": maximum_age_seconds,
    }
    levels = _levels(candles, close)
    atr_now, rsi_now = atr[last], rsi[last]
    ema_values = [ema20[last], ema50[last], ema200[last]]
    macd_now, signal_now = macd[last], macd_signal[last]
    average_volume = sum(volumes[-21:-1]) / 20
    breakout_high = max(item["high"] for item in candles[-21:-1])
    breakout_low = min(item["low"] for item in candles[-21:-1])
    volume_ratio = volumes[last] / average_volume if average_volume > 0 else None

    bullish = (
        ema_values[0] is not None and ema_values[1] is not None and ema_values[2] is not None
        and ema_values[0] > ema_values[1] > ema_values[2] and close > ema_values[0]
        and rsi_now is not None and 50 <= rsi_now <= 70
        and macd_now is not None and signal_now is not None and macd_now > signal_now
        and close > breakout_high and volume_ratio is not None and volume_ratio >= 1.2
    )
    bearish = (
        ema_values[0] is not None and ema_values[1] is not None and ema_values[2] is not None
        and ema_values[0] < ema_values[1] < ema_values[2] and close < ema_values[0]
        and rsi_now is not None and 30 <= rsi_now <= 50
        and macd_now is not None and signal_now is not None and macd_now < signal_now
        and close < breakout_low and volume_ratio is not None and volume_ratio >= 1.2
    )
    direction = "bullish" if bullish else "bearish" if bearish else (
        "bullish" if ema_values[0] and ema_values[1] and ema_values[2]
        and ema_values[0] > ema_values[1] > ema_values[2] else
        "bearish" if ema_values[0] and ema_values[1] and ema_values[2]
        and ema_values[0] < ema_values[1] < ema_values[2] else "sideways_or_mixed"
    )
    signal: dict[str, Any] = {"status": "confirmed", "direction": direction, "reasons": []}
    if bullish or bearish:
        risk = (atr_now or 0) * 1.5
        sign = 1 if bullish else -1
        stop = close - sign * risk
        signal.update({
            "status": "confirmed", "entry": close, "stop_loss": stop,
            "targets": [close + sign * risk * multiple for multiple in (1, 2, 3)],
            "risk_unit": risk,
            "reasons": [
                "EMA 20/50/200 aligned with price", "MACD line agrees with direction",
                "RSI is inside the configured trend band", "Closed candle broke the prior 20-candle range",
                "Quote volume is at least 1.2x the prior 20-candle average",
            ],
        })
    else:
        signal = {"status": "no_signal", "direction": direction, "reasons": [
            "The closed-candle EMA, MACD, RSI, breakout, and relative-volume conditions did not all agree."
        ]}
    if data_freshness["status"] == "stale":
        signal = {
            "status": "no_signal",
            "direction": direction,
            "entry": None,
            "stop_loss": None,
            "targets": [],
            "reasons": ["Signal withheld because the latest closed candle is stale."],
        }

    def series(values):
        return [None if value is None else round(value, 10) for value in values]

    report = {
        "symbol": symbol.upper(), "market_type": market_type, "interval": interval,
        "source": "Binance public klines", "generated_at": (fetched_at or datetime.now(UTC)).isoformat(),
        "candle_count": len(candles), "closed_candles_only": True,
        "latest_candle_time": latest_candle_time.isoformat(),
        "data_freshness": data_freshness,
        "last_price": close, "trend": direction, "signal": signal,
        "levels": levels,
        "indicators": {
            "ema20": series(ema20), "ema50": series(ema50), "ema200": series(ema200),
            "rsi14": series(rsi), "macd": series(macd),
            "macd_signal": series(macd_signal), "macd_histogram": series(macd_hist),
            "atr14": series(atr), "vwap": series(vwap), "volume_ratio_20": volume_ratio,
        },
        "candles": candles,
    }
    report["advanced"] = _advanced_structure(candles)
    add_signal_strength(report)
    return report



def render_png(report: dict[str, Any]) -> bytes:
    width, height = 1600, 1200
    image = Image.new("RGB", (width, height), "#09111f")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 24)
        small = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 20)
        title_font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 34)
    except OSError:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 24)
            small = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 20)
            title_font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 34)
        except OSError:
            font = small = title_font = ImageFont.load_default()

    all_candles = report.get("candles", [])
    candles = all_candles[-75:]
    if not candles:
        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue()

    offset = len(all_candles) - len(candles)
    indicators = report.get("indicators", {})
    symbol = report.get("symbol", "")
    interval = report.get("interval", "")
    market_type = report.get("market_type", "").upper()

    # Clean compact header
    draw.text((48, 28), f"{symbol}  •  {interval}  •  {market_type}", fill="#f1f5f9", font=title_font)
    legend_x = width - 290
    draw.text((legend_x, 36), "EMA 20", fill="#f6c85f", font=small)
    draw.text((legend_x + 115, 36), "EMA 50", fill="#60a5fa", font=small)
    draw.line((48, 82, width - 48, 82), fill="#1e293b", width=2)

    left, right = 48, width - 155
    top, price_bottom = 105, 920
    volume_top, volume_bottom = 955, 1145

    low = min(x["low"] for x in candles)
    high = max(x["high"] for x in candles)
    signal = report.get("signal", {"status": "no_signal", "direction": ""})
    if signal.get("status") == "confirmed":
        lvl_vals = [v for v in (signal.get("entry"), signal.get("stop_loss"), *signal.get("targets", [])) if v is not None]
        if lvl_vals:
            low = min(low, *lvl_vals)
            high = max(high, *lvl_vals)
    span = max(high - low, high * 0.001)
    low -= span * 0.09
    high += span * 0.09
    chart_width = right - left
    step = chart_width / len(candles)

    def y_price(value: float) -> int:
        return int(price_bottom - (value - low) / (high - low) * (price_bottom - top))

    def fmt_p(v: float) -> str:
        return f"{v:,.2f}" if v >= 10 else (f"{v:.4f}" if v >= 0.1 else f"{v:.6f}")

    # Subtle horizontal grid + right-side TradingView-style Y-axis
    for fraction in range(6):
        y = top + (price_bottom - top) * fraction // 5
        draw.line((left, y, right, y), fill="#162238", width=1)
        price = high - (high - low) * fraction / 5
        draw.text((right + 14, y - 12), fmt_p(price), fill="#94a3b8", font=small)

    # Support & Resistance dashed lines
    def draw_level(value: float | None, label: str, color: str) -> None:
        if value is None or not (low <= value <= high):
            return
        y = y_price(value)
        for x in range(left, right, 18):
            draw.line((x, y, min(x + 10, right), y), fill=color, width=2)
        draw.rounded_rectangle((right + 8, y - 16, width - 16, y + 16), radius=6, fill=color)
        draw.text(((right + 8 + width - 16) // 2, y), fmt_p(value), fill="#09111f", font=small, anchor="mm")

    levels = report.get("levels", {})
    draw_level(levels.get("support"), "SUPPORT", "#22d3ee")
    draw_level(levels.get("resistance"), "RESISTANCE", "#fb7185")

    # Crisp large candlesticks
    for index, candle in enumerate(candles):
        x = int(left + step * (index + 0.5))
        is_up = candle.get("close", 0) >= candle.get("open", 0)
        color = "#22c98a" if is_up else "#f43f5e"
        draw.line((x, y_price(candle.get("high", 0)), x, y_price(candle.get("low", 0))), fill=color, width=3)
        body_top, body_bottom = sorted((y_price(candle.get("open", 0)), y_price(candle.get("close", 0))))
        body_bottom = max(body_bottom, body_top + 3)
        half = max(4, int(step * 0.34))
        draw.rectangle((x - half, body_top, x + half, body_bottom), fill=color)

    # EMA 20 & EMA 50 smooth overlays
    for key, color in (("ema20", "#f6c85f"), ("ema50", "#60a5fa")):
        values = indicators.get(key, [None] * len(all_candles))[offset:]
        points = [(int(left + step * (i + 0.5)), y_price(v)) for i, v in enumerate(values) if v is not None and low <= v <= high]
        if len(points) > 1:
            draw.line(points, fill=color, width=3)

    # Current price highlight line + tag
    last_p = float(report.get("last_price", candles[-1]["close"]))
    if low <= last_p <= high:
        yp = y_price(last_p)
        draw.line((left, yp, right, yp), fill="#e2e8f0", width=2)
        draw.rounded_rectangle((right + 8, yp - 18, width - 16, yp + 18), radius=6, fill="#f8fafc")
        draw.text(((right + 8 + width - 16) // 2, yp), fmt_p(last_p), fill="#09111f", font=font, anchor="mm")

    # Volume bars panel
    draw.line((left, volume_top - 14, right, volume_top - 14), fill="#1e293b", width=1)
    max_vol = max((x.get("quote_volume", 0) for x in candles), default=1) or 1
    for index, candle in enumerate(candles):
        x = int(left + step * (index + 0.5))
        y = int(volume_bottom - candle.get("quote_volume", 0) / max_vol * (volume_bottom - volume_top))
        color = "#1b7f5c" if candle.get("close", 0) >= candle.get("open", 0) else "#9f2b42"
        half = max(3, int(step * 0.34))
        draw.rectangle((x - half, y, x + half, volume_bottom), fill=color)

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()



class ChartIntelligenceService:
    def __init__(self, rest_client, artifact_dir: str | Path = "data/charts",
                 minimum_draft_confidence: float = CHART_DRAFT_MIN_CONFIDENCE) -> None:
        self.rest = rest_client
        self.minimum_draft_confidence = min(0.999, max(0.001, float(minimum_draft_confidence)))
        self.artifact_dir = Path(artifact_dir)
        self._lock = asyncio.Lock()
        self._cache: dict[tuple[str, str, str], tuple[float, dict[str, Any], bytes]] = {}

    async def generate(self, symbol: str, market_type: str, interval: str):
        symbol = symbol.strip().upper()
        market_type = market_type.strip().lower()
        interval = interval.strip()
        if market_type not in {"spot", "futures"}:
            raise ValueError("market_type_invalid")
        if interval not in INTERVALS:
            raise ValueError("interval_invalid")
        if not symbol.isascii() or not symbol.isalnum() or not 1 <= len(symbol) <= 20:
            raise ValueError("symbol_invalid")
        key = (market_type, symbol, interval)
        cached = self._cache.get(key)
        if cached and time.monotonic() - cached[0] < 30:
            return cached[1], cached[2]
        async with self._lock:
            cached = self._cache.get(key)
            if cached and time.monotonic() - cached[0] < 30:
                return cached[1], cached[2]
            raw = await self.rest.klines(symbol, market_type, interval, limit=MAX_CANDLES)
            generated_at = datetime.now(UTC)
            report = analyze_klines(
                raw, symbol=symbol, market_type=market_type, interval=interval,
                fetched_at=generated_at,
            )
            higher_frames = {"15m": ("1h", "4h"), "1h": ("4h", "1d"),
                             "4h": ("1d", "1w"), "1d": ("1w",), "1w": ()}[interval]
            frame_results = []
            for higher_interval in higher_frames:
                try:
                    higher_rows = await self.rest.klines(
                        symbol, market_type, higher_interval, limit=MAX_CANDLES
                    )
                    frame_results.append(_timeframe_trend(higher_rows, higher_interval, generated_at))
                except (httpx.HTTPError, OSError, RuntimeError, ValueError):
                    frame_results.append({"interval": higher_interval, "trend": "unavailable",
                                          "closed_candle_count": 0,
                                          "basis": "higher timeframe data request unavailable"})
            report["multi_timeframe"] = {
                "primary_interval": interval,
                "higher_timeframes": frame_results,
                "aligned_count": sum(x["trend"] == report["trend"] for x in frame_results),
                "required_alignment": min(1, len(frame_results)),
                "basis": "EMA20/50/200 alignment and close location on closed candles; no substitute data",
            }
            if report["signal"]["status"] == "confirmed":
                aligned = report["multi_timeframe"]["aligned_count"]
                if frame_results and aligned == 0:
                    report["signal"].update({"status": "no_signal", "entry": None,
                                             "stop_loss": None, "targets": [],
                                             "reasons": report["signal"]["reasons"] + [
                                                 "Entry withheld: neither requested higher timeframe confirms the primary timeframe trend."]})
                else:
                    report["signal"]["strength"] = min(100, report["signal"].get("strength", 0) + 10 * aligned)
                    report["signal"]["reasons"].append(
                        f"Higher timeframe confirmation: {aligned}/{len(frame_results)} frames align."
                    )
            report_id = hashlib.sha256(
                json.dumps({"market": market_type, "symbol": symbol, "interval": interval,
                            "candle": report["candles"][-1],
                            "higher": report["multi_timeframe"]["higher_timeframes"]},
                           sort_keys=True).encode()
            ).hexdigest()
            report["report_id"] = report_id
            report["image_url"] = f"/api/charts/artifacts/{report_id}.png"
            png = render_png(report)
            self.artifact_dir.mkdir(parents=True, exist_ok=True)
            image_path = self.artifact_dir / f"{report_id}.png"
            json_path = self.artifact_dir / f"{report_id}.json"
            image_tmp = image_path.with_suffix(".png.tmp")
            json_tmp = json_path.with_suffix(".json.tmp")
            image_tmp.write_bytes(png)
            json_tmp.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            image_tmp.replace(image_path)
            json_tmp.replace(json_path)
            self._cache[key] = (time.monotonic(), report, png)
            return report, png

    async def create_review_draft(self, runtime, report: dict[str, Any],
                                  research_article_id: str | None = None,
                                  news_item: dict[str, Any] | None = None):
        """Create a chart-backed event and pass it through the existing writer/review path."""
        scenario_payload: dict | None = None
        if research_article_id:
            try:
                from sqlalchemy import select

                from app.storage.database import ResearchArticleRecord
                async with runtime.database.sessions() as session:
                    stmt = select(ResearchArticleRecord).where(
                        ResearchArticleRecord.article_id == research_article_id
                    )
                    row = (await session.execute(stmt)).scalar_one_or_none()
                    if row and row.payload:
                        import json as _json
                        article_payload = _json.loads(row.payload)
                        sc = article_payload.get("scenario")
                        if isinstance(sc, dict) and not sc.get("error"):
                            scenario_payload = sc
            except Exception as e:
                scenario_payload = None
                log.warning("scenario_load_failed", extra={"article_id": research_article_id, "error": str(e)})

        if not runtime.content_writer.config.enabled:
            raise ValueError("content_writer_disabled")
        interval_seconds = INTERVAL_SECONDS[report["interval"]]
        source_time = datetime.fromisoformat(report["latest_candle_time"])
        if source_time.tzinfo is None:
            source_time = source_time.replace(tzinfo=UTC)
        now = datetime.now(UTC)
        age = max(0.0, (now - source_time).total_seconds())
        if age > interval_seconds * 2:
            raise ValueError("chart_data_stale")
        news_identity = news_item.get("item_id") if news_item else None
        news_key = f"{news_identity}:{report['report_id']}" if news_identity else None
        event_id = (f"news-{hashlib.sha256(news_key.encode()).hexdigest()[:48]}"
                    if news_key else f"chart-{report['report_id']}")
        title_hint = (f"News and technical context: {report['symbol']}" if news_item else
                      f"Technical chart analysis: {report['symbol']} {report['interval']}")
        summary_hint = (
            (f"Source report: {news_item['title']} | {news_item['source']} | "
             f"published_at={news_item.get('published_at')}; temporal overlap does not establish causality. "
             if news_item else "")
            + f"Descriptive trend: {report['trend']}; "
            + ("technical signal conditions confirmed. " if report["signal"]["status"] == "confirmed"
               else "no confirmed entry signal; not all indicator conditions aligned. ")
            + f"Last closed price: {report['last_price']:.8g} USDT."
        )
        existing = await runtime.content_writer.repository.latest_for_event(event_id)
        if existing:
            return existing

        metrics = report["indicators"]
        last_index = report["candle_count"] - 1
        facts = [
            ("price", report["last_price"], "USDT"),
            ("ema20", metrics["ema20"][last_index], "USDT"),
            ("ema50", metrics["ema50"][last_index], "USDT"),
            ("ema200", metrics["ema200"][last_index], "USDT"),
            ("rsi14", metrics["rsi14"][last_index], "index_points"),
            ("macd_histogram", metrics["macd_histogram"][last_index], "USDT"),
            ("atr14", metrics["atr14"][last_index], "USDT"),
            ("volume_ratio_20", metrics["volume_ratio_20"], "ratio"),
            ("support", report["levels"].get("support"), "USDT"),
            ("resistance", report["levels"].get("resistance"), "USDT"),
        ]
        evidence = []
        for index, (kind, value, unit) in enumerate(facts):
            if value is None:
                continue
            evidence.append(EvidenceItem(
                evidence_id=hashlib.sha256(f"{event_id}:{kind}".encode()).hexdigest()[:32],
                event_id=event_id, evidence_type=kind, source_module="binance_klines",
                source_group="market_data", source_market=report["market_type"],
                symbol=report["symbol"], observed_at=now, source_event_time=source_time,
                value=float(value), unit=unit, direction=report["trend"] if report["trend"] in {"bullish", "bearish"} else "neutral",
                contribution_score=80, reliability_score=95, freshness_seconds=age,
                freshness_status="fresh" if age <= interval_seconds * 2 else "stale",
                readiness_status="ready", relation="supports",
                explanation_ar=f"قيمة محسوبة من شموع Binance المغلقة؛ آخر إغلاق {report['latest_candle_time']}.",
                raw_reference={"kind": "binance_kline", "field": kind, "window": report["interval"], "id": report["report_id"]},
                calculation_version="chart-1.0.0",
            ))
        if len(evidence) < 5:
            raise ValueError("chart_evidence_incomplete")
        completeness = round(len(evidence) / len(facts) * 100, 2)
        score, confidence, breakdown = EventScorer(ContentEngineConfig()).score(evidence, [], completeness)
        if score < 75 or confidence < 75:
            raise ValueError("chart_evidence_below_review_threshold")
        signal = report["signal"]
        chart_meta = {
            "report_id": report["report_id"], "image_url": report["image_url"],
            "signal_status": signal["status"], "signal_direction": signal["direction"],
            "closed_candles_only": True, "market_type": report["market_type"],
            "indicator_periods": {"ema": [20, 50, 200], "rsi": 14, "macd": [12, 26, 9], "atr": 14, "volume_lookback": 20},
            "interval": report["interval"], "candle_time": report["latest_candle_time"],
            "last_price": report["last_price"], "ema20": metrics["ema20"][last_index],
            "ema50": metrics["ema50"][last_index], "ema200": metrics["ema200"][last_index],
            "rsi14": metrics["rsi14"][last_index],
            "macd_histogram": metrics["macd_histogram"][last_index],
            "reasons": signal["reasons"], "levels": report["levels"],
            "trade_levels": {key: signal.get(key) for key in ("entry", "stop_loss", "targets")},
        }
        if research_article_id:
            chart_meta["research_article_id"] = research_article_id
        if scenario_payload:
            chart_meta["ai_scenario"] = scenario_payload
        if news_item:
            chart_meta["news_context"] = {
                "item_id": news_item["item_id"], "title": news_item["title"],
                "source": news_item["source"], "url": news_item["url"],
                "published_at": news_item.get("published_at"),
                "event_time_status": news_item.get("event_time_status"),
                "event_type": news_item.get("event_type"),
                "classification_confidence": news_item.get("classification_confidence"),
                "causality_claim": False,
            }
        if report.get("image_studio"):
            chart_meta["image_studio"] = report["image_studio"]
        direction = signal["direction"] if signal["direction"] in {"bullish", "bearish"} else "neutral"
        event = MarketContentEvent(
            event_id=event_id, symbol=report["symbol"], market=report["market_type"],
            event_type=EventType.CHART_TECHNICAL_ANALYSIS,
            detected_at=now, event_time=now, window_start=source_time, window_end=source_time,
            direction=direction,
            title_hint=title_hint,
            summary_hint=summary_hint,
            event_score=score, confidence_score=confidence, data_completeness=completeness,
            freshness_status="fresh", evidence_count=len(evidence),
            supporting_evidence_count=len(evidence), conflicting_evidence_count=0,
            readiness_status="ready", severity="medium" if signal["status"] == "confirmed" else "low",
            duplicate_status="unique", status="accepted", calculation_version="chart-1.0.0",
            metadata={"chart_studio": chart_meta, "confidence_score": confidence,
                      "minimum_confidence": self.minimum_draft_confidence},
            evidence=evidence, score_breakdown=breakdown,
        )
        fingerprint = hashlib.sha256(f"chart:{event_id}".encode()).hexdigest()
        await runtime.content_events.repository.save(event, fingerprint)
        draft = await runtime.content_writer.generate(event_id, request_source="chart_studio")
        try:
            if hasattr(runtime, "telegram_review") and runtime.telegram_review is not None:
                await runtime.telegram_review.queue_draft(
                    draft.draft_id,
                    source="chart_studio_queue",
                )
        except Exception:
            # فشل الإدخال في طابور المراجعة لا يكسر إنشاء الـ draft.
            # يمكن اعتماد المسودة لاحقاً عبر /approve который ينشئ مراجعة مباشرة.
            pass
        return draft

    def artifact_path(self, report_id: str) -> Path | None:
        if len(report_id) != 64 or any(ch not in "0123456789abcdef" for ch in report_id):
            return None
        path = (self.artifact_dir / f"{report_id}.png").resolve()
        if path.parent != self.artifact_dir.resolve() or not path.is_file():
            return None
        return path
