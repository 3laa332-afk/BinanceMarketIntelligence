from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from statistics import mean, pstdev

from app.models.market import NormalizedTrade


@dataclass
class TradeFlowMetrics:
    symbol: str
    market_type: str
    window_seconds: int
    buy_volume: float
    sell_volume: float
    delta: float
    cvd: float
    taker_ratio: float
    trades_per_second: float | None
    rate_sample_seconds: float
    rate_ready: bool
    trade_count: int
    average_trade: float
    largest_trade: float
    volume_zscore: float
    large_trade: bool
    snapshot_generated_at: datetime
    window_start: datetime
    window_end: datetime
    first_trade_time: datetime | None
    last_trade_time: datetime | None


class TradeFlowEngine:
    def __init__(self, windows: tuple[int, ...] = (10, 60, 300, 900)) -> None:
        self.windows = windows
        self.trades: dict[tuple[str, str], deque[NormalizedTrade]] = defaultdict(deque)
        self.cvd: dict[tuple[str, str], float] = defaultdict(float)
        self.history: dict[tuple[str, str, int], deque[float]] = defaultdict(
            lambda: deque(maxlen=120)
        )
        self.first_seen: dict[tuple[str, str], datetime] = {}
        self.realtime_cache: dict[tuple[str, str, int], TradeFlowMetrics] = {}
        self.last_realtime_calc: dict[tuple[str, str, int], float] = {}

    def _add_trade(self, trade: NormalizedTrade) -> tuple[str, str]:
        key = (trade.market_type, trade.symbol)
        queue = self.trades[key]
        queue.append(trade)
        self.first_seen.setdefault(key, trade.receive_time)
        signed = trade.quote_quantity if trade.side == "buy" else -trade.quote_quantity
        self.cvd[key] += signed
        cutoff = datetime.now(UTC) - timedelta(seconds=max(self.windows))
        while queue and queue[0].event_time < cutoff:
            queue.popleft()
        return key

    def ingest(self, trade: NormalizedTrade) -> list[TradeFlowMetrics]:
        key = self._add_trade(trade)
        return [self.calculate(key, seconds) for seconds in self.windows]

    def ingest_realtime(
        self, trade: NormalizedTrade, seconds: int = 60, interval: float = 1.0
    ) -> tuple[TradeFlowMetrics, bool]:
        key = self._add_trade(trade)
        cache_key = (key[0], key[1], seconds)
        now = trade.receive_time.timestamp()
        cached = self.realtime_cache.get(cache_key)
        if cached and now - self.last_realtime_calc.get(cache_key, 0) < interval:
            return replace(cached, cvd=self.cvd[key]), False
        metrics = self.calculate(key, seconds)
        self.realtime_cache[cache_key] = metrics
        self.last_realtime_calc[cache_key] = now
        return metrics, True

    def calculate(self, key: tuple[str, str], seconds: int) -> TradeFlowMetrics:
        now = datetime.now(UTC)
        cutoff = now - timedelta(seconds=seconds)
        selected = [t for t in self.trades[key] if t.event_time >= cutoff]
        buys = sum(t.quote_quantity for t in selected if t.side == "buy")
        sells = sum(t.quote_quantity for t in selected if t.side == "sell")
        sizes = [t.quote_quantity for t in selected]
        weighted_count = sum(t.trade_count for t in selected)
        total = buys + sells
        hist = self.history[(key[0], key[1], seconds)]
        sigma = pstdev(hist) if len(hist) >= 5 else 0
        zscore = (total - mean(hist)) / sigma if sigma else 0
        hist.append(total)
        baseline = mean(sizes) + 3 * pstdev(sizes) if len(sizes) >= 5 else float("inf")
        observed_seconds = min(
            float(seconds), max(0.0, (now - self.first_seen[key]).total_seconds())
        )
        rate_ready = observed_seconds >= 5 and bool(selected)
        return TradeFlowMetrics(
            symbol=key[1],
            market_type=key[0],
            window_seconds=seconds,
            buy_volume=buys,
            sell_volume=sells,
            delta=buys - sells,
            cvd=self.cvd[key],
            taker_ratio=buys / sells if sells else (float("inf") if buys else 1),
            trades_per_second=weighted_count / observed_seconds if rate_ready else None,
            rate_sample_seconds=observed_seconds,
            rate_ready=rate_ready,
            trade_count=weighted_count,
            average_trade=total / weighted_count if weighted_count else 0,
            largest_trade=max(
                (t.max_quote_quantity or t.quote_quantity for t in selected), default=0
            ),
            volume_zscore=zscore,
            large_trade=bool(
                selected
                and (selected[-1].max_quote_quantity or selected[-1].quote_quantity) > baseline
            ),
            snapshot_generated_at=now,
            window_start=cutoff,
            window_end=now,
            first_trade_time=selected[0].event_time if selected else None,
            last_trade_time=selected[-1].event_time if selected else None,
        )
