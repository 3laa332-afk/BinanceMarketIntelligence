from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any
from uuid import uuid4

from app.models.market import NormalizedTrade


def _quantile(values: list[float], probability: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


@dataclass
class LargeTradeEvent:
    event_id: str
    market_type: str
    symbol: str
    event_type: str
    aggressive_side: str
    event_time: datetime
    receive_time: datetime
    price: float
    quantity: float
    notional_usdt: float
    percentile: float
    robust_zscore: float
    size_vs_median: float
    price_impact_bps: float | None
    spread_at_event: float | None
    nearby_depth_usdt: float | None
    baseline_samples: int
    severity: str
    evidence: list[str]
    data_freshness: str
    trade_count: int = 1
    duration_seconds: float = 0.0

    @property
    def side(self) -> str:
        return self.aggressive_side

    @property
    def relative_size(self) -> float:
        return self.size_vs_median

    @property
    def confidence(self) -> float:
        # Backward-compatible name. It is an evidence score, not trade confidence.
        return min(97.0, 55 + min(30, max(0, self.robust_zscore) * 3))

    def as_dict(self) -> dict[str, Any]:
        row = asdict(self)
        row.update(
            {
                "side": self.side,
                "relative_size": self.relative_size,
                "confidence": self.confidence,
                "evidence_score": self.confidence,
            }
        )
        return row


class LargeTradeEngine:
    def __init__(
        self,
        *,
        max_samples: int = 1000,
        min_samples: int = 20,
        max_events: int = 5000,
    ) -> None:
        self.max_samples = max_samples
        self.min_samples = min_samples
        self.sizes: dict[tuple[str, str], deque[float]] = defaultdict(
            lambda: deque(maxlen=max_samples)
        )
        self.sample_times: dict[tuple[str, str], datetime] = {}
        self.events: deque[LargeTradeEvent] = deque(maxlen=max_events)
        self.cluster_events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self.clusters: dict[tuple[str, str, str], deque[LargeTradeEvent]] = defaultdict(deque)
        self.received = 0
        self.processed = 0
        self.dropped = 0
        self.last_event_time: datetime | None = None

    def baseline(self, market_type: str, symbol: str) -> dict[str, Any]:
        key = (market_type, symbol.upper())
        values = list(self.sizes[key])
        center = median(values) if values else 0.0
        deviations = [abs(value - center) for value in values]
        mad = median(deviations) if deviations else 0.0
        updated = self.sample_times.get(key)
        age = max(0.0, (datetime.now(UTC) - updated).total_seconds()) if updated else None
        ready = len(values) >= self.min_samples
        return {
            "market_type": market_type,
            "symbol": symbol.upper(),
            "baseline_status": "ready" if ready else "collecting_samples",
            "sample_count": len(values),
            "baseline_age": age,
            "threshold_p90": _quantile(values, 0.90),
            "threshold_p95": _quantile(values, 0.95),
            "threshold_p99": _quantile(values, 0.99),
            "median_notional": center,
            "mad": mad,
            "data_quality": "good"
            if ready and age is not None and age <= 90
            else ("collecting_samples" if not ready else "stale"),
        }

    def ingest(
        self,
        trade: NormalizedTrade,
        market_context: dict[str, Any] | None = None,
    ) -> LargeTradeEvent | None:
        self.received += 1
        key = (trade.market_type, trade.symbol)
        observed = trade.max_quote_quantity or trade.quote_quantity
        baseline = self.baseline(*key)
        history = self.sizes[key]
        history.append(observed)
        self.sample_times[key] = trade.receive_time
        self.processed += 1
        if baseline["sample_count"] < self.min_samples:
            return None

        center = float(baseline["median_notional"])
        mad = float(baseline["mad"])
        robust_z = (
            0.6745 * (observed - center) / mad
            if mad > 1e-12
            else (observed / center - 1 if center else 0.0)
        )
        threshold = max(
            float(baseline["threshold_p95"]),
            center + 6 * mad,
            center * 3,
        )
        if observed < threshold:
            return None
        percentile = sum(value <= observed for value in history) / len(history) * 100
        relative = observed / center if center else 0.0
        event_type = "large_trade"
        severity = "large"
        if observed >= max(float(baseline["threshold_p99"]), center * 10):
            event_type, severity = "very_large_trade", "very_large"
        if observed >= max(float(baseline["threshold_p99"]) * 2, center * 25):
            event_type, severity = "extreme_trade", "extreme"

        context = market_context or {}
        event = LargeTradeEvent(
            event_id=uuid4().hex,
            market_type=trade.market_type,
            symbol=trade.symbol,
            event_type=event_type,
            aggressive_side=trade.side,
            event_time=trade.event_time,
            receive_time=trade.receive_time,
            price=trade.price,
            quantity=trade.quantity,
            notional_usdt=observed,
            percentile=percentile,
            robust_zscore=robust_z,
            size_vs_median=relative,
            price_impact_bps=context.get("price_impact_bps"),
            spread_at_event=context.get("spread_bps"),
            nearby_depth_usdt=context.get("nearby_depth_usdt"),
            baseline_samples=int(baseline["sample_count"]),
            severity=severity,
            evidence=[
                f"median_usdt={center:.2f}",
                f"p95_usdt={baseline['threshold_p95']:.2f}",
                f"p99_usdt={baseline['threshold_p99']:.2f}",
                f"robust_z={robust_z:.2f}",
            ],
            data_freshness="live"
            if (trade.receive_time - trade.event_time).total_seconds() <= 5
            else "stale",
        )
        cluster = self._update_cluster(event, context)
        if cluster:
            event.event_type = cluster["event_type"]
            event.trade_count = cluster["trade_count"]
            event.duration_seconds = cluster["duration_seconds"]
        self.events.append(event)
        self.last_event_time = event.event_time
        return event

    def _update_cluster(
        self, event: LargeTradeEvent, context: dict[str, Any]
    ) -> dict[str, Any] | None:
        key = (event.market_type, event.symbol, event.aggressive_side)
        cluster = self.clusters[key]
        cluster.append(event)
        cutoff = event.event_time - timedelta(seconds=60)
        while cluster and cluster[0].event_time < cutoff:
            cluster.popleft()
        selected = [
            item for item in cluster if item.event_time >= event.event_time - timedelta(seconds=10)
        ]
        if len(selected) < 3:
            return None
        total = sum(item.notional_usdt for item in selected)
        duration = (selected[-1].event_time - selected[0].event_time).total_seconds()
        price_change_bps = (
            (selected[-1].price / selected[0].price - 1) * 10_000 if selected[0].price else 0.0
        )
        event_type = f"aggressive_{event.aggressive_side}_cluster"
        absorption = "unclear"
        if (
            context.get("orderbook_quality") == "healthy"
            and abs(price_change_bps) <= 5
            and context.get("nearby_depth_usdt", 0) >= total * 0.25
        ):
            absorption = f"possible_{event.aggressive_side}_absorption"
        result = {
            "cluster_id": uuid4().hex,
            "market_type": event.market_type,
            "symbol": event.symbol,
            "event_type": event_type,
            "aggressive_side": event.aggressive_side,
            "trade_count": len(selected),
            "total_notional_usdt": total,
            "buy_notional_usdt": total if event.aggressive_side == "buy" else 0.0,
            "sell_notional_usdt": total if event.aggressive_side == "sell" else 0.0,
            "delta": total if event.aggressive_side == "buy" else -total,
            "largest_trade": max(item.notional_usdt for item in selected),
            "duration_seconds": duration,
            "price_change_bps": price_change_bps,
            "spread_change_bps": context.get("spread_change_bps"),
            "liquidity_change_usdt": context.get("liquidity_change_usdt"),
            "absorption": absorption,
            "event_time": event.event_time,
            "data_freshness": event.data_freshness,
        }
        self.cluster_events.append(result)
        return result

    def latest(
        self,
        symbol: str | None = None,
        market_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = [
            item
            for item in reversed(self.events)
            if (symbol is None or item.symbol == symbol.upper())
            and (market_type is None or item.market_type == market_type)
        ]
        return [item.as_dict() for item in rows[:limit]]

    def latest_clusters(self, symbol: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        rows = [
            row
            for row in reversed(self.cluster_events)
            if symbol is None or row["symbol"] == symbol.upper()
        ]
        return rows[:limit]

    def diagnostics(self) -> dict[str, Any]:
        baselines = [self.baseline(*key) for key in self.sizes]
        return {
            "status": "healthy" if self.processed else "starting",
            "received": self.received,
            "processed": self.processed,
            "dropped": self.dropped,
            "pending": 0,
            "baselines": len(baselines),
            "baselines_ready": sum(row["baseline_status"] == "ready" for row in baselines),
            "events": len(self.events),
            "clusters": len(self.cluster_events),
            "last_event_time": self.last_event_time,
            "max_samples_per_symbol": self.max_samples,
        }
