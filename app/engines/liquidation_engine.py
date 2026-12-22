from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from app.models.market import LiquidationEvent


def _percentile(values: list[float], probability: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int((len(ordered) - 1) * probability))]


class LiquidationEngine:
    def __init__(
        self,
        windows: tuple[int, ...] = (10, 60, 300, 900),
        *,
        max_events_per_symbol: int = 5000,
        min_baseline_samples: int = 10,
    ) -> None:
        self.windows = windows
        self.max_events_per_symbol = max_events_per_symbol
        self.min_baseline_samples = min_baseline_samples
        self.events: dict[str, deque[LiquidationEvent]] = defaultdict(
            lambda: deque(maxlen=max_events_per_symbol)
        )
        self.baselines: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=1000))
        self.latest_metrics: dict[str, dict[str, Any]] = {}
        self.received = 0
        self.processed = 0
        self.dropped = 0
        self.last_event_time: datetime | None = None

    def ingest(
        self, event: LiquidationEvent, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.received += 1
        queue = self.events[event.symbol]
        queue.append(event)
        self.baselines[event.symbol].append(event.quote_quantity)
        cutoff = event.event_time - timedelta(seconds=max(self.windows))
        while queue and queue[0].event_time < cutoff:
            queue.popleft()
        result: dict[str, Any] = {
            "symbol": event.symbol,
            "event": event.model_dump(mode="json"),
            "windows": {},
        }
        now = event.event_time
        baseline_values = list(self.baselines[event.symbol])
        baseline_median = median(baseline_values)
        deviations = [abs(value - baseline_median) for value in baseline_values]
        baseline_mad = median(deviations) if deviations else 0.0
        p95 = _percentile(baseline_values, 0.95)
        ready = len(baseline_values) >= self.min_baseline_samples
        context = context or {}
        for seconds in self.windows:
            selected = [
                item for item in queue if item.event_time >= now - timedelta(seconds=seconds)
            ]
            short_notional = sum(
                item.quote_quantity
                for item in selected
                if item.liquidated_position_side == "short" or item.side == "buy"
            )
            long_notional = sum(
                item.quote_quantity
                for item in selected
                if item.liquidated_position_side == "long" or item.side == "sell"
            )
            total = short_notional + long_notional
            imbalance = (short_notional - long_notional) / total if total else 0.0
            velocity = total / max(
                1.0,
                (selected[-1].event_time - selected[0].event_time).total_seconds()
                if len(selected) > 1
                else seconds,
            )
            dynamic_threshold = max(
                p95 * 3,
                baseline_median + 8 * baseline_mad,
                10_000.0,
            )
            burst = len(selected) >= 3 and total >= max(
                100_000.0, dynamic_threshold if ready else 100_000.0
            )
            severe = ready and len(selected) >= 5 and total >= max(dynamic_threshold * 3, p95 * 8)
            price_change = context.get("price_change_pct")
            cascade = (
                severe
                and len(selected) >= 8
                and price_change is not None
                and abs(float(price_change)) >= 0.3
                and seconds >= 60
            )
            classification = "normal_liquidation_activity"
            if not ready:
                classification = "insufficient_data"
            elif cascade:
                classification = "possible_liquidation_cascade"
            elif severe:
                classification = "severe_liquidation_burst"
            elif burst:
                classification = "liquidation_burst"
            nearby_liquidity = context.get("nearby_depth_usdt")
            market_volume = context.get("quote_volume")
            result["windows"][str(seconds)] = {
                "window_seconds": seconds,
                "long_liquidations": long_notional,
                "short_liquidations": short_notional,
                "total": total,
                "count": len(selected),
                "largest_event": max((item.quote_quantity for item in selected), default=0.0),
                "intensity_usdt_per_second": total / seconds,
                "velocity_usdt_per_second": velocity,
                "imbalance": imbalance,
                "liquidation_to_volume_ratio": (total / market_volume if market_volume else None),
                "liquidation_to_nearby_liquidity": (
                    total / nearby_liquidity if nearby_liquidity else None
                ),
                "price_change_pct": price_change,
                "spread_change_bps": context.get("spread_change_bps"),
                "oi_change_pct": context.get("open_interest_change_pct"),
                "burst": burst,
                "severe_burst": severe,
                "possible_cascade": cascade,
                "classification": classification,
                "baseline_samples": len(baseline_values),
                "baseline_median": baseline_median,
                "baseline_mad": baseline_mad,
                "data_freshness": "live"
                if (event.receive_time - event.event_time).total_seconds() <= 5
                else "stale",
            }
        one_minute = result["windows"]["60"]
        result.update(
            {
                "buy_liquidations": one_minute["short_liquidations"],
                "sell_liquidations": one_minute["long_liquidations"],
                "total": one_minute["total"],
            }
        )
        self.latest_metrics[event.symbol] = result
        self.processed += 1
        self.last_event_time = event.event_time
        return result

    def latest_events(self, symbol: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        events = [
            event
            for key, queue in self.events.items()
            if symbol is None or key == symbol.upper()
            for event in queue
        ]
        events.sort(key=lambda event: event.event_time, reverse=True)
        return [event.model_dump(mode="json") for event in events[:limit]]

    def aggregates(self, symbol: str | None = None, window: int = 60) -> list[dict[str, Any]]:
        return [
            {"symbol": key, **metrics["windows"][str(window)]}
            for key, metrics in self.latest_metrics.items()
            if str(window) in metrics["windows"] and (symbol is None or key == symbol.upper())
        ]

    def diagnostics(self) -> dict[str, Any]:
        return {
            "status": "healthy" if self.processed else "starting",
            "stream_status": "connected_no_recent_events" if not self.processed else "receiving",
            "received": self.received,
            "processed": self.processed,
            "dropped": self.dropped,
            "pending": 0,
            "symbols": len(self.events),
            "events_retained": sum(len(queue) for queue in self.events.values()),
            "last_event_time": self.last_event_time,
            "source_limit": (
                "Binance forceOrder is a throttled public snapshot stream; "
                "it is not guaranteed to contain every liquidation."
            ),
        }
