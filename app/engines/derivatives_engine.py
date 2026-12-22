from __future__ import annotations

from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from statistics import mean, pstdev
from typing import Any


def classify_price_oi(price_change_pct: float, oi_change_pct: float, epsilon: float = 0.01) -> str:
    if abs(price_change_pct) < epsilon or abs(oi_change_pct) < epsilon:
        return "neutral_or_mixed"
    if price_change_pct > 0 and oi_change_pct > 0:
        return "probable_new_long_positioning"
    if price_change_pct > 0 and oi_change_pct < 0:
        return "probable_short_covering"
    if price_change_pct < 0 and oi_change_pct > 0:
        return "probable_new_short_positioning"
    return "probable_long_unwinding"


class DerivativesEngine:
    WINDOWS = (10, 60, 300, 900, 3600)

    def __init__(self, max_samples: int = 720) -> None:
        self.max_samples = max_samples
        self.oi_history: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=max_samples)
        )
        self.funding_history: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=max_samples)
        )
        self.states: dict[str, dict[str, Any]] = {}
        self.received = 0
        self.processed = 0
        self.dropped = 0
        self.last_oi_update: datetime | None = None
        self.last_funding_update: datetime | None = None

    def ingest_open_interest(
        self,
        symbol: str,
        open_interest: float,
        price: float | None,
        event_time: datetime,
    ) -> dict[str, Any]:
        symbol = symbol.upper()
        history = self.oi_history[symbol]
        if history and event_time <= history[-1]["event_time"]:
            return self.states.get(symbol, {})
        snapshot = {
            "event_time": event_time,
            "open_interest": float(open_interest),
            "price": float(price) if price else None,
        }
        history.append(snapshot)
        self.received += 1
        self.processed += 1
        self.last_oi_update = event_time
        metrics = self._oi_metrics(symbol, event_time)
        self.states.setdefault(symbol, {}).update(metrics)
        return metrics

    def ingest_funding(
        self,
        symbol: str,
        funding_rate: float,
        event_time: datetime,
        next_funding_time: datetime | None = None,
    ) -> dict[str, Any]:
        symbol = symbol.upper()
        history = self.funding_history[symbol]
        history.append(
            {
                "event_time": event_time,
                "funding_rate": float(funding_rate),
                "next_funding_time": next_funding_time,
            }
        )
        self.last_funding_update = event_time
        values = [row["funding_rate"] for row in history]
        avg = mean(values)
        std = pstdev(values) if len(values) > 1 else 0.0
        zscore = (funding_rate - avg) / std if std else 0.0
        percentile = sum(value <= funding_rate for value in values) / len(values) * 100
        direction = "neutral"
        if funding_rate >= 0.001:
            direction = "extreme_positive"
        elif funding_rate <= -0.001:
            direction = "extreme_negative"
        elif funding_rate > 0:
            direction = "positive"
        elif funding_rate < 0:
            direction = "negative"
        metrics = {
            "funding_rate": funding_rate,
            "funding_change": funding_rate - values[-2] if len(values) > 1 else None,
            "funding_percentile": percentile,
            "funding_zscore": zscore,
            "funding_state": direction,
            "next_funding_time": next_funding_time,
            "funding_freshness": "live"
            if (datetime.now(UTC) - event_time).total_seconds() <= 90
            else "stale",
            "funding_sample_count": len(values),
        }
        self.states.setdefault(symbol, {}).update(metrics)
        return metrics

    def _oi_metrics(self, symbol: str, now: datetime) -> dict[str, Any]:
        history = self.oi_history[symbol]
        current = history[-1]
        windows: dict[str, dict[str, Any]] = {}
        for seconds in self.WINDOWS:
            cutoff = now - timedelta(seconds=seconds)
            previous = next(
                (row for row in history if row["event_time"] >= cutoff),
                history[0],
            )
            absolute = current["open_interest"] - previous["open_interest"]
            percentage = (
                absolute / previous["open_interest"] * 100 if previous["open_interest"] else None
            )
            elapsed = max(1.0, (current["event_time"] - previous["event_time"]).total_seconds())
            windows[str(seconds)] = {
                "oi_change_absolute": absolute,
                "oi_change_pct": percentage,
                "oi_velocity_per_second": absolute / elapsed,
                "sample_count": sum(row["event_time"] >= cutoff for row in history),
            }
        values = [row["open_interest"] for row in history]
        avg = mean(values)
        std = pstdev(values) if len(values) > 1 else 0.0
        primary = windows["60"]
        return {
            "open_interest": current["open_interest"],
            "open_interest_change_absolute": primary["oi_change_absolute"],
            "open_interest_change_pct": primary["oi_change_pct"],
            "open_interest_velocity": primary["oi_velocity_per_second"],
            "open_interest_zscore": ((current["open_interest"] - avg) / std if std else 0.0),
            "oi_freshness": "live" if (datetime.now(UTC) - now).total_seconds() <= 90 else "stale",
            "oi_sample_count": len(history),
            "oi_windows": windows,
            "oi_last_update": now,
        }

    def diagnostics(self) -> dict[str, Any]:
        return {
            "status": "healthy" if self.processed else "starting",
            "received": self.received,
            "processed": self.processed,
            "dropped": self.dropped,
            "pending": 0,
            "oi_symbols_tracked": len(self.oi_history),
            "oi_last_update": self.last_oi_update,
            "funding_last_update": self.last_funding_update,
            "max_samples_per_symbol": self.max_samples,
        }
