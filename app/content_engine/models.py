from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from math import isfinite
from typing import Any, Literal

from pydantic import BaseModel, Field


class EventType(StrEnum):
    BREAKOUT_ATTEMPT = "BREAKOUT_ATTEMPT"
    FAILED_BREAKOUT = "FAILED_BREAKOUT"
    LIQUIDATION_BURST = "LIQUIDATION_BURST"
    OPEN_INTEREST_EXPANSION = "OPEN_INTEREST_EXPANSION"
    OPEN_INTEREST_FLUSH = "OPEN_INTEREST_FLUSH"
    SPOT_FUTURES_DIVERGENCE = "SPOT_FUTURES_DIVERGENCE"
    BASIS_ANOMALY = "BASIS_ANOMALY"
    LEAD_LAG_SHIFT = "LEAD_LAG_SHIFT"
    ORDER_BOOK_WALL = "ORDER_BOOK_WALL"
    LIQUIDITY_VACUUM = "LIQUIDITY_VACUUM"
    LARGE_TRADE_CLUSTER = "LARGE_TRADE_CLUSTER"
    CVD_PRICE_DIVERGENCE = "CVD_PRICE_DIVERGENCE"
    VOLUME_EXPANSION = "VOLUME_EXPANSION"
    DOMINANCE_LEVEL_BREAK = "DOMINANCE_LEVEL_BREAK"
    FUNDING_EXTREME = "FUNDING_EXTREME"
    MULTI_EVIDENCE_MARKET_EVENT = "MULTI_EVIDENCE_MARKET_EVENT"
    TREND_MARKET_READING = "TREND_MARKET_READING"
    CHART_TECHNICAL_ANALYSIS = "CHART_TECHNICAL_ANALYSIS"


MANUAL_REVIEW_ONLY_EVENT_TYPES = frozenset(
    {
        EventType.DOMINANCE_LEVEL_BREAK.value,
        EventType.LIQUIDATION_BURST.value,
        EventType.LIQUIDITY_VACUUM.value,
        EventType.ORDER_BOOK_WALL.value,
        EventType.LARGE_TRADE_CLUSTER.value,
        EventType.CVD_PRICE_DIVERGENCE.value,
        EventType.VOLUME_EXPANSION.value,
        EventType.CHART_TECHNICAL_ANALYSIS.value,
    }
)

SQUARE_GROWTH_EVENT_TYPES = frozenset(
    {
        EventType.DOMINANCE_LEVEL_BREAK.value,
        EventType.VOLUME_EXPANSION.value,
        EventType.ORDER_BOOK_WALL.value,
        EventType.TREND_MARKET_READING.value,
        # Reviewer-built chart drafts are included so the manual-review publisher
        # worker can drain them; they still require a human review record
        # (MANUAL_REVIEW_ONLY) and clear the confidence gate below.
        EventType.CHART_TECHNICAL_ANALYSIS.value,
    }
)

# Chart drafts may run against a strict indicator signal or a descriptive
# trend; the latter exposes a lower confidence ceiling. The default gate accepts
# either, and the runtime setting can raise or lower it within (0, 1).
CHART_DRAFT_MIN_CONFIDENCE = 0.5

DEFAULT_SQUARE_EXCLUDED_STABLECOINS = frozenset(
    {"USDC", "FDUSD", "DAI", "TUSD", "USDE", "BUSD", "USDP", "USD1"}
)
_SQUARE_QUOTE_ASSETS = frozenset(
    {
        "USDT", "USDC", "FDUSD", "TUSD", "BUSD", "USDP", "USD1", "DAI",
        "USDE", "USD", "BTC", "ETH", "BNB", "TRY", "EUR", "GBP", "BRL",
        "AUD", "BIDR", "IDRT", "RUB", "UAH", "NGN", "ZAR", "PLN", "ARS",
        "MXN", "JPY",
    }
)


def is_excluded_square_stablecoin(
    symbol: str, excluded_assets: set[str] | frozenset[str]
) -> bool:
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return False
    for separator in ("/", "_", ":"):
        if separator in symbol:
            symbol = symbol.split(separator, 1)[0].strip()
            break
    excluded = {str(asset).strip().upper() for asset in excluded_assets}
    if symbol in excluded:
        return True
    return any(
        symbol.startswith(asset) and symbol[len(asset):] in _SQUARE_QUOTE_ASSETS | excluded
        for asset in excluded
    )


def qualifies_square_growth_event(
    event_type: str | EventType, metadata: dict[str, Any] | None
) -> bool:
    event_type = getattr(event_type, "value", event_type)
    metadata = metadata if isinstance(metadata, dict) else {}

    def number(key: str) -> float | None:
        value = metadata.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        value = float(value)
        return value if isfinite(value) else None

    if event_type == EventType.DOMINANCE_LEVEL_BREAK.value:
        direction = metadata.get("crossing_direction")
        level, current = number("crossed_level_percent"), number("current_percent")
        return (
            level is not None
            and current is not None
            and 0 <= level <= 100
            and 0 <= current <= 100
            and (
                direction == "up" and current >= level
                or direction == "down" and current <= level
            )
        )
    if event_type == EventType.VOLUME_EXPANSION.value:
        zscore, volume = number("volume_zscore"), number("volume_usdt")
        return zscore is not None and zscore >= 3 and volume is not None and volume > 0
    if event_type == EventType.ORDER_BOOK_WALL.value:
        strength = number("wall_strength_zscore")
        depth, volume = number("depth_imbalance"), number("volume_usdt")
        return (
            metadata.get("liquidity_data_live") is True
            and strength is not None
            and strength >= 3
            and depth is not None
            and -1 <= depth <= 1
            and volume is not None
            and volume > 0
        )
    if event_type == EventType.TREND_MARKET_READING.value:
        rank = number("trend_rank")
        return (
            metadata.get("fallback_trend_reading") is True
            and metadata.get("ranking_live_fallback") is True
            and rank is not None
            and 1 <= rank <= 5
        )
    if event_type == EventType.CHART_TECHNICAL_ANALYSIS.value:
        chart = metadata.get("chart_studio")
        if not (
            isinstance(chart, dict)
            and chart.get("signal_status") in {"confirmed", "no_signal"}
            and chart.get("closed_candles_only") is True
            and bool(chart.get("report_id"))
            and isinstance(chart.get("last_price"), (int, float))
            and isinstance(chart.get("ema20"), (int, float))
            and isinstance(chart.get("rsi14"), (int, float))
        ):
            return False
        threshold = number("minimum_confidence")
        if threshold is None:
            threshold = CHART_DRAFT_MIN_CONFIDENCE
        confidence = number("confidence_score")
        if confidence is not None and confidence > 1:
            confidence /= 100
        return confidence is not None and confidence >= threshold
    return False


Direction = Literal["bullish", "bearish", "neutral", "mixed", "unknown"]
Relation = Literal["supports", "contradicts", "partial", "neutral", "unavailable"]
EventStatus = Literal["candidate", "accepted", "rejected", "expired", "duplicate", "insufficient_data"]


class EvidenceItem(BaseModel):
    evidence_id: str
    event_id: str
    evidence_type: str
    source_module: str
    source_group: str
    source_market: str
    symbol: str
    observed_at: datetime
    source_event_time: datetime | None
    value: float | None = None
    baseline_value: float | None = None
    normalized_value: float | None = None
    unit: str = ""
    direction: Direction = "unknown"
    contribution_score: float = Field(0, ge=0, le=100)
    reliability_score: float = Field(0, ge=0, le=100)
    freshness_seconds: float | None = None
    freshness_status: Literal["fresh", "stale", "unavailable"] = "unavailable"
    readiness_status: str = "unavailable"
    relation: Relation = "unavailable"
    explanation_ar: str
    raw_reference: dict[str, Any] = Field(default_factory=dict)
    calculation_version: str


class ScoreComponent(BaseModel):
    key: str
    value: float
    reason: str


class EventConflict(BaseModel):
    evidence_id: str
    reason: str
    penalty: float


class MarketContentEvent(BaseModel):
    event_id: str
    symbol: str
    market: str
    event_type: EventType
    detected_at: datetime
    event_time: datetime
    window_start: datetime
    window_end: datetime
    direction: Direction
    title_hint: str
    summary_hint: str
    event_score: float = Field(0, ge=0, le=100)
    confidence_score: float = Field(0, ge=0, le=100)
    data_completeness: float = Field(0, ge=0, le=100)
    freshness_status: str
    evidence_count: int = 0
    supporting_evidence_count: int = 0
    conflicting_evidence_count: int = 0
    readiness_status: str
    severity: Literal["low", "medium", "high", "critical"] = "low"
    novelty_score: float = Field(100, ge=0, le=100)
    duplicate_status: str = "unique"
    status: EventStatus = "candidate"
    calculation_version: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    evidence: list[EvidenceItem] = Field(default_factory=list, exclude=True)
    score_breakdown: list[ScoreComponent] = Field(default_factory=list, exclude=True)
    conflicts: list[EventConflict] = Field(default_factory=list, exclude=True)
