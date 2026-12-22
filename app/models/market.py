from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

MarketType = Literal["spot", "futures"]


class MarketBase(BaseModel):
    exchange: str = "binance"
    market_type: MarketType
    symbol: str
    event_time: datetime
    receive_time: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str


class NormalizedTrade(MarketBase):
    trade_id: int
    price: float
    quantity: float
    quote_quantity: float
    side: Literal["buy", "sell"]
    trade_count: int = 1
    max_quote_quantity: float | None = None


class OrderBookUpdate(MarketBase):
    first_update_id: int
    final_update_id: int
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]


class BestBidAsk(MarketBase):
    bid_price: float
    bid_quantity: float
    ask_price: float
    ask_quantity: float

    @property
    def spread(self) -> float:
        return self.ask_price - self.bid_price

    @property
    def spread_bps(self) -> float:
        mid = (self.ask_price + self.bid_price) / 2
        return self.spread / mid * 10_000 if mid else 0


class Candle(MarketBase):
    interval: str
    open_time: datetime
    close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    closed: bool


class MarkPrice(MarketBase):
    mark_price: float
    index_price: float
    funding_rate: float
    next_funding_time: datetime | None = None


class FundingSnapshot(MarketBase):
    funding_rate: float
    funding_time: datetime | None = None


class OpenInterestSnapshot(MarketBase):
    open_interest: float
    price: float | None = None


class LongShortSnapshot(MarketBase):
    long_short_ratio: float
    long_account: float | None = None
    short_account: float | None = None


class LiquidationEvent(MarketBase):
    liquidation_id: str | None = None
    side: Literal["buy", "sell", "unknown"]
    liquidated_position_side: Literal["long", "short", "unknown"] = "unknown"
    price: float
    average_price: float | None = None
    quantity: float
    filled_quantity: float | None = None
    quote_quantity: float
    order_status: str
    time_in_force: str | None = None
    trade_time: datetime | None = None


class MarketEvent(MarketBase):
    event_type: str
    severity: Literal["info", "watch", "warning", "critical"] = "info"
    confidence: float = Field(ge=0, le=100)
    title: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None


class IntelligenceSignal(MarketBase):
    score: float = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=100)
    regime: str
    risk_level: str
    summary: str
    components: dict[str, float] = Field(default_factory=dict)
    supporting_evidence: list[str] = Field(default_factory=list)
    opposing_evidence: list[str] = Field(default_factory=list)
    bullish_scenario: str = ""
    bearish_scenario: str = ""
    data_fresh: bool = True


def utc_from_ms(value: float | None) -> datetime:
    numeric = float(value or 0)
    if numeric and numeric < 100_000_000_000:
        raise ValueError("Binance event timestamp must be milliseconds, not seconds")
    return datetime.fromtimestamp(numeric / 1000, tz=UTC)
