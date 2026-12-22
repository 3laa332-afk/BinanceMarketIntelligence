from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from statistics import median
from typing import Any


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _mad(values: list[float], center: float | None = None) -> float:
    if not values:
        return 0.0
    center = median(values) if center is None else center
    return median(abs(value - center) for value in values)


def _correlation(left: list[float], right: list[float]) -> float | None:
    size = min(len(left), len(right))
    if size < 3:
        return None
    left, right = left[-size:], right[-size:]
    left_mean, right_mean = sum(left) / size, sum(right) / size
    numerator = sum((a - left_mean) * (b - right_mean) for a, b in zip(left, right))
    denominator = math.sqrt(
        sum((value - left_mean) ** 2 for value in left)
        * sum((value - right_mean) ** 2 for value in right)
    )
    return numerator / denominator if denominator else None


@dataclass
class SpotFuturesPair:
    symbol: str
    base_asset: str
    quote_asset: str
    spot_symbol: str | None
    futures_symbol: str | None
    spot_status: str
    futures_status: str
    comparable: bool
    reason_if_not_comparable: str | None
    discovered_at: datetime
    updated_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "discovered_at": self.discovered_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class MarketPairMatcher:
    """Matches active markets by official base/quote metadata, never by suffix guessing."""

    def __init__(self) -> None:
        self.pairs: dict[tuple[str, str], SpotFuturesPair] = {}

    def refresh(self, markets: Iterable[Any]) -> list[SpotFuturesPair]:
        now = datetime.now(UTC)
        grouped: dict[tuple[str, str], dict[str, Any]] = defaultdict(dict)
        for item in markets:
            if not getattr(item, "active", False) or getattr(item, "status", "") != "TRADING":
                continue
            grouped[(item.base_asset.upper(), item.quote_asset.upper())][item.market_type] = item
        active_keys = set(grouped)
        for key, sides in grouped.items():
            spot, futures = sides.get("spot"), sides.get("futures")
            comparable = spot is not None and futures is not None
            reason = None
            if not comparable:
                reason = "futures_missing" if spot else "spot_missing"
            existing = self.pairs.get(key)
            self.pairs[key] = SpotFuturesPair(
                symbol=(spot or futures).symbol,
                base_asset=key[0],
                quote_asset=key[1],
                spot_symbol=spot.symbol if spot else None,
                futures_symbol=futures.symbol if futures else None,
                spot_status=spot.status if spot else "missing",
                futures_status=futures.status if futures else "missing",
                comparable=comparable,
                reason_if_not_comparable=reason,
                discovered_at=existing.discovered_at if existing else now,
                updated_at=now,
            )
        for key in set(self.pairs) - active_keys:
            del self.pairs[key]
        return list(self.pairs.values())

    def comparable(self) -> list[SpotFuturesPair]:
        return [pair for pair in self.pairs.values() if pair.comparable]

    def symbol_pair(self, symbol: str) -> SpotFuturesPair | None:
        symbol = symbol.upper()
        return next(
            (
                pair
                for pair in self.pairs.values()
                if pair.spot_symbol == symbol or pair.futures_symbol == symbol
            ),
            None,
        )


@dataclass
class PricePoint:
    event_time: datetime
    receive_time: datetime
    price: float
    source: str


class SpotFuturesBasisEngine:
    def __init__(
        self,
        *,
        max_points: int = 3600,
        stale_seconds: float = 15.0,
        rest_stale_seconds: float = 90.0,
        max_source_skew_seconds: float = 2.0,
        min_baseline_samples: int = 8,
    ) -> None:
        self.max_points = max_points
        self.stale_seconds = stale_seconds
        self.rest_stale_seconds = rest_stale_seconds
        self.max_source_skew_seconds = max_source_skew_seconds
        self.min_baseline_samples = min_baseline_samples
        self.prices: dict[tuple[str, str, str], PricePoint] = {}
        self.history: dict[str, deque[tuple[datetime, float]]] = defaultdict(
            lambda: deque(maxlen=max_points)
        )
        self.states: dict[str, dict[str, Any]] = {}
        self.stale_rejected = 0
        self.insufficient_samples = 0
        self.calculation_latency_ms = 0.0

    def ingest(
        self,
        market_type: str,
        symbol: str,
        price: float,
        event_time: datetime,
        receive_time: datetime,
        source: str,
    ) -> None:
        if price <= 0:
            return
        kind = (
            "mark"
            if source == "markPrice"
            else (
                "mid"
                if source in {"bookTicker_mid", "orderbook_mid", "rest_bookTicker_mid"}
                else "last"
            )
        )
        self.prices[(market_type, symbol.upper(), kind)] = PricePoint(
            event_time, receive_time, price, source
        )

    def _point(self, market: str, symbol: str, kind: str) -> PricePoint | None:
        return self.prices.get((market, symbol, kind))

    def calculate(self, pair: SpotFuturesPair, now: datetime | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        now = now or datetime.now(UTC)
        symbol = pair.symbol
        spot_last = self._point("spot", pair.spot_symbol or symbol, "last")
        futures_last = self._point("futures", pair.futures_symbol or symbol, "last")
        mark = self._point("futures", pair.futures_symbol or symbol, "mark")
        spot_mid = self._point("spot", pair.spot_symbol or symbol, "mid")
        futures_mid = self._point("futures", pair.futures_symbol or symbol, "mid")
        result: dict[str, Any] = {
            "symbol": symbol,
            "base_asset": pair.base_asset,
            "quote_asset": pair.quote_asset,
            "readiness": "warming_up",
            "reason": "missing_price_source",
            "spot_price": None,
            "futures_price": None,
            "spot_last_price": spot_last.price if spot_last else None,
            "futures_last_price": futures_last.price if futures_last else None,
            "mark_price": mark.price if mark else None,
            "spot_mid_price": spot_mid.price if spot_mid else None,
            "futures_mid_price": futures_mid.price if futures_mid else None,
            "basis_price_source": None,
            "spot_source_age_seconds": None,
            "futures_source_age_seconds": None,
            "event_time_skew_seconds": None,
            "annualized_basis": None,
            "updated_at": now.isoformat(),
        }
        if not (spot_last and futures_last) and not (spot_mid and futures_mid):
            self.insufficient_samples += 1
            self.states[symbol] = result
            return result

        def source_quality(
            spot_point: PricePoint | None, futures_point: PricePoint | None
        ) -> tuple[float, float, float] | None:
            if not spot_point or not futures_point:
                return None
            return (
                max(0.0, (now - spot_point.event_time).total_seconds()),
                max(0.0, (now - futures_point.event_time).total_seconds()),
                abs((spot_point.event_time - futures_point.event_time).total_seconds()),
            )

        last_quality = source_quality(spot_last, futures_last)
        mid_quality = source_quality(spot_mid, futures_mid)
        def freshness_limit(
            spot_point: PricePoint | None, futures_point: PricePoint | None
        ) -> float:
            if (
                spot_point
                and futures_point
                and spot_point.source.startswith("rest_")
                and futures_point.source.startswith("rest_")
            ):
                return self.rest_stale_seconds
            return self.stale_seconds

        last_limit = freshness_limit(spot_last, futures_last)
        mid_limit = freshness_limit(spot_mid, futures_mid)
        if last_quality and max(last_quality[:2]) <= last_limit and (
            last_quality[2] <= self.max_source_skew_seconds
        ):
            spot, futures = spot_last, futures_last
            spot_age, futures_age, skew = last_quality
            price_source = "last"
        elif mid_quality and max(mid_quality[:2]) <= mid_limit and (
            mid_quality[2] <= self.max_source_skew_seconds
        ):
            spot, futures = spot_mid, futures_mid
            spot_age, futures_age, skew = mid_quality
            price_source = "mid"
        else:
            quality = last_quality or mid_quality
            if quality is None:
                self.insufficient_samples += 1
                self.states[symbol] = result
                return result
            spot_age, futures_age, skew = quality
            selected_limit = last_limit if last_quality else mid_limit
            if spot_age > selected_limit:
                result.update(readiness="stale", reason="spot_stale")
            elif futures_age > selected_limit:
                result.update(readiness="stale", reason="futures_stale")
            else:
                result.update(readiness="partial", reason="source_time_skew")
            self.stale_rejected += 1
            self.states[symbol] = result
            return result
        assert spot is not None and futures is not None
        result.update(
            {
                "spot_price": spot.price,
                "futures_price": futures.price,
                "basis_price_source": price_source,
                "spot_source_age_seconds": spot_age,
                "futures_source_age_seconds": futures_age,
                "event_time_skew_seconds": skew,
                "spot_event_time": spot.event_time.isoformat(),
                "futures_event_time": futures.event_time.isoformat(),
            }
        )
        absolute = futures.price - spot.price
        basis_pct = absolute / spot.price * 100
        basis_bps = basis_pct * 100
        mark_basis_pct = (mark.price - spot.price) / spot.price * 100 if mark else None
        history = self.history[symbol]
        if not history or history[-1][0] != max(spot.event_time, futures.event_time):
            history.append((max(spot.event_time, futures.event_time), basis_pct))
        cutoff = now - timedelta(minutes=15)
        while history and history[0][0] < cutoff:
            history.popleft()
        values = [value for _, value in history]
        center = median(values)
        mad = _mad(values, center)
        robust_z = 0.6745 * (basis_pct - center) / mad if mad else 0.0

        def change(seconds: int) -> float | None:
            target = now - timedelta(seconds=seconds)
            previous = next((value for ts, value in history if ts >= target), None)
            return basis_pct - previous if previous is not None else None

        change_10s, change_60s = change(10), change(60)
        velocity = change_10s / 10 if change_10s is not None else None
        if len(values) < self.min_baseline_samples:
            readiness, reason = "warming_up", "baseline_warmup"
            self.insufficient_samples += 1
        else:
            readiness, reason = "ready", None
        movement = "stable"
        if change_10s is not None and mad:
            if change_10s > mad:
                movement = "widening"
            elif change_10s < -mad:
                movement = "narrowing"
        basis_state = "premium" if basis_pct > 0 else ("discount" if basis_pct < 0 else "near_normal")
        if abs(robust_z) >= 3.5:
            basis_state = "unusual_deviation"
        result.update(
            {
                "readiness": readiness,
                "reason": reason,
                "absolute_basis": absolute,
                "basis_pct": basis_pct,
                "basis_bps": basis_bps,
                "mark_basis_pct": mark_basis_pct,
                "mark_basis_spot_source": price_source,
                "basis_state": basis_state,
                "movement": movement,
                "change_10s": change_10s,
                "change_60s": change_60s,
                "change_5m": change(300),
                "change_15m": change(900),
                "mean_basis_pct": sum(values) / len(values),
                "median_basis_pct": center,
                "mad_basis_pct": mad,
                "robust_zscore": robust_z,
                "min_basis_pct": min(values),
                "max_basis_pct": max(values),
                "basis_velocity_pct_per_second": velocity,
                "sample_count": len(values),
            }
        )
        self.states[symbol] = result
        self.calculation_latency_ms = (time.perf_counter() - started) * 1000
        return result

    def cleanup(self, active_symbols: set[str]) -> None:
        for symbol in set(self.history) - active_symbols:
            del self.history[symbol]
            self.states.pop(symbol, None)
        for key in list(self.prices):
            if key[1] not in active_symbols:
                del self.prices[key]


class LeadLagEngine:
    """Bounded return-based lead/lag analysis using exchange event timestamps."""

    WINDOWS = (30, 60, 300, 900)
    LAGS_MS = (250, 500, 1000, 2000, 3000, 5000, 10000)

    def __init__(
        self,
        *,
        grid_ms: int = 1000,
        max_points: int = 7200,
        min_samples: int = 24,
        stale_seconds: float = 5.0,
        min_coverage: float = 0.50,
        min_improvement: float = 0.05,
    ) -> None:
        self.grid_ms = grid_ms
        self.max_points = max_points
        self.min_samples = min_samples
        self.stale_seconds = stale_seconds
        self.min_coverage = min_coverage
        self.min_improvement = min_improvement
        self.series: dict[tuple[str, str], deque[PricePoint]] = defaultdict(
            lambda: deque(maxlen=max_points)
        )
        self.states: dict[tuple[str, int], dict[str, Any]] = {}
        self._candidate_history: dict[tuple[str, int], deque[str]] = defaultdict(
            lambda: deque(maxlen=3)
        )
        self.stale_rejected = 0
        self.insufficient_samples = 0

    def ingest(
        self,
        market_type: str,
        symbol: str,
        price: float,
        event_time: datetime,
        receive_time: datetime,
        source: str,
    ) -> None:
        if price <= 0:
            return
        queue = self.series[(market_type, symbol.upper())]
        if queue and event_time < queue[-1].event_time:
            return
        queue.append(PricePoint(event_time, receive_time, price, source))

    def _grid(
        self, points: deque[PricePoint], cutoff: datetime, now: datetime
    ) -> dict[int, PricePoint]:
        result: dict[int, PricePoint] = {}
        # Event-time samples are appended in order. Walking backward lets short
        # windows stop at their cutoff instead of rescanning the full 7,200-point
        # history for every pair and every update.
        for point in reversed(points):
            if point.event_time < cutoff:
                break
            if point.event_time <= now:
                bucket = int(point.event_time.timestamp() * 1000 // self.grid_ms)
                result.setdefault(bucket, point)
        return result

    def _aligned_grid(
        self,
        spot_points: deque[PricePoint],
        futures_points: deque[PricePoint],
        cutoff: datetime,
        now: datetime,
    ) -> tuple[dict[int, PricePoint], dict[int, PricePoint]]:
        spot_raw = self._grid(spot_points, cutoff, now)
        futures_raw = self._grid(futures_points, cutoff, now)
        start = int(cutoff.timestamp() * 1000 // self.grid_ms)
        end = int(now.timestamp() * 1000 // self.grid_ms)
        max_fill_buckets = max(1, 2000 // self.grid_ms)
        aligned_spot: dict[int, PricePoint] = {}
        aligned_futures: dict[int, PricePoint] = {}
        last_spot: tuple[int, PricePoint] | None = None
        last_futures: tuple[int, PricePoint] | None = None
        for bucket in range(start, end + 1):
            if bucket in spot_raw:
                last_spot = (bucket, spot_raw[bucket])
            if bucket in futures_raw:
                last_futures = (bucket, futures_raw[bucket])
            if (
                last_spot
                and last_futures
                and bucket - last_spot[0] <= max_fill_buckets
                and bucket - last_futures[0] <= max_fill_buckets
            ):
                aligned_spot[bucket] = last_spot[1]
                aligned_futures[bucket] = last_futures[1]
        return aligned_spot, aligned_futures

    def analyze(
        self, pair: SpotFuturesPair, window_seconds: int = 60, now: datetime | None = None
    ) -> dict[str, Any]:
        if window_seconds not in self.WINDOWS:
            raise ValueError(f"window must be one of {self.WINDOWS}")
        now = now or datetime.now(UTC)
        symbol = pair.symbol
        spot_points = self.series[("spot", pair.spot_symbol or symbol)]
        futures_points = self.series[("futures", pair.futures_symbol or symbol)]
        base = {
            "symbol": symbol,
            "window_seconds": window_seconds,
            "readiness": "warming_up",
            "leader": "inconclusive",
            "best_lag_ms": None,
            "zero_lag_correlation": None,
            "best_correlation": None,
            "improvement": None,
            "sample_count": 0,
            "coverage": 0.0,
            "stability": 0.0,
            "evidence_score": 0.0,
            "uses_returns": True,
            "time_basis": "exchange_event_time",
            "resolution_ms": self.grid_ms,
            "requested_lags_ms": list(self.LAGS_MS),
            "effective_lags_ms": [
                lag for lag in self.LAGS_MS if lag >= self.grid_ms
            ],
            "causality_warning": "Statistical correlation does not establish causality.",
            "updated_at": now.isoformat(),
        }
        if not spot_points or not futures_points:
            self.insufficient_samples += 1
            return base
        spot_age = max(0.0, (now - spot_points[-1].event_time).total_seconds())
        futures_age = max(0.0, (now - futures_points[-1].event_time).total_seconds())
        if max(spot_age, futures_age) > self.stale_seconds:
            self.stale_rejected += 1
            return {**base, "readiness": "stale", "reason": "source_stale"}
        cutoff = now - timedelta(seconds=window_seconds)
        spot_grid, futures_grid = self._aligned_grid(
            spot_points, futures_points, cutoff, now
        )
        common = sorted(set(spot_grid) & set(futures_grid))
        expected = max(1, int(window_seconds * 1000 / self.grid_ms))
        coverage = len(common) / expected
        if len(common) < self.min_samples or coverage < self.min_coverage:
            self.insufficient_samples += 1
            return {
                **base,
                "sample_count": len(common),
                "coverage": coverage,
                "reason": "insufficient_samples_or_coverage",
            }
        spot_returns = [
            math.log(spot_grid[b].price / spot_grid[a].price)
            for a, b in pairwise(common)
            if spot_grid[a].price > 0 and spot_grid[b].price > 0
        ]
        futures_returns = [
            math.log(futures_grid[b].price / futures_grid[a].price)
            for a, b in pairwise(common)
            if futures_grid[a].price > 0 and futures_grid[b].price > 0
        ]
        zero = _correlation(spot_returns, futures_returns)
        candidates: list[tuple[float, int]] = []
        for lag_ms in (lag for lag in self.LAGS_MS if lag >= self.grid_ms):
            lag = max(1, lag_ms // self.grid_ms)
            if len(spot_returns) <= lag + 3:
                continue
            spot_leads = _correlation(spot_returns[:-lag], futures_returns[lag:])
            futures_leads = _correlation(spot_returns[lag:], futures_returns[:-lag])
            if spot_leads is not None:
                candidates.append((spot_leads, lag_ms))
            if futures_leads is not None:
                candidates.append((futures_leads, -lag_ms))
        if zero is None or not candidates:
            self.insufficient_samples += 1
            return {**base, "sample_count": len(spot_returns), "coverage": coverage}
        best_corr, signed_lag = max(candidates, key=lambda value: abs(value[0]))
        improvement = abs(best_corr) - abs(zero)
        proposed = (
            "spot_leads"
            if signed_lag > 0
            else ("futures_leads" if signed_lag < 0 else "synchronous")
        )
        half = max(self.min_samples // 2, len(spot_returns) // 2)
        sub_a = _correlation(spot_returns[:half], futures_returns[:half])
        sub_b = _correlation(spot_returns[-half:], futures_returns[-half:])
        stability = (
            1.0 - min(1.0, abs(sub_a - sub_b) / 2)
            if sub_a is not None and sub_b is not None
            else 0.0
        )
        rejection_reason = None
        if improvement < self.min_improvement:
            rejection_reason = "marginal_improvement"
        elif abs(best_corr) < 0.35:
            rejection_reason = "correlation_below_threshold"
        elif stability < 0.45:
            rejection_reason = "stability_below_threshold"
        if rejection_reason:
            proposed = "inconclusive"
        history = self._candidate_history[(symbol, window_seconds)]
        history.append(proposed)
        leader = proposed if len(history) >= 2 and history[-1] == history[-2] else "inconclusive"
        readiness = "ready" if leader != "inconclusive" else "partial"
        evidence = min(
            100.0,
            max(0.0, abs(best_corr) * 45 + improvement * 250 + coverage * 25 + stability * 15),
        )
        result = {
            **base,
            "readiness": readiness,
            "leader": leader,
            "candidate_leader": proposed,
            "best_lag_ms": abs(signed_lag),
            "zero_lag_correlation": zero,
            "best_correlation": best_corr,
            "improvement": improvement,
            "sample_count": len(spot_returns),
            "coverage": coverage,
            "stability": stability,
            "evidence_score": evidence,
            "spot_event_age_seconds": spot_age,
            "futures_event_age_seconds": futures_age,
            "receive_time_skew_ms": abs(
                (
                    spot_points[-1].receive_time - futures_points[-1].receive_time
                ).total_seconds()
                * 1000
            ),
            "reason": rejection_reason,
        }
        self.states[(symbol, window_seconds)] = result
        return result

    def cleanup(self, active_symbols: set[str]) -> None:
        for key in list(self.series):
            if key[1] not in active_symbols:
                del self.series[key]
        for key in list(self.states):
            if key[0] not in active_symbols:
                del self.states[key]


class SpotFuturesEngine:
    """Phase 2.4 facade retaining the legacy ``analyze(symbol)`` API."""

    def __init__(
        self, *, queue_capacity: int = 10_000, min_samples: int = 8
    ) -> None:
        self.matcher = MarketPairMatcher()
        self.basis = SpotFuturesBasisEngine()
        self.lead_lag = LeadLagEngine()
        self.states: dict[str, dict[str, Any]] = {}
        self.received = 0
        self.processed = 0
        self.coalesced = 0
        self.dropped = 0
        self.high_watermark = 0
        self.queue_capacity = queue_capacity
        self.last_snapshot: datetime | None = None
        self.update_calculation_latency_ms = 0.0
        self.lead_lag_calculation_latency_ms = 0.0
        self.initialization_state = "not_started"
        self._pairs_initialized = False
        self.lead_lag_eligible_symbols: set[str] = set()
        self._legacy_min_samples = min_samples

    def refresh_pairs(self, markets: Iterable[Any]) -> list[SpotFuturesPair]:
        pairs = self.matcher.refresh(markets)
        self._pairs_initialized = True
        active = {
            symbol
            for pair in self.matcher.comparable()
            for symbol in (pair.spot_symbol, pair.futures_symbol)
            if symbol
        }
        self.basis.cleanup(active)
        self.lead_lag.cleanup(self.lead_lag_eligible_symbols & active)
        self.initialization_state = "warming_up" if pairs else "discovering_pairs"
        return pairs

    def set_lead_lag_eligible(self, symbols: Iterable[str]) -> None:
        """Update Deep/Advanced membership without resetting unchanged buffers."""
        eligible = {
            symbol.upper()
            for symbol in symbols
            if self.matcher.symbol_pair(symbol)
            and self.matcher.symbol_pair(symbol).comparable
        }
        self.lead_lag_eligible_symbols = eligible
        self.lead_lag.cleanup(eligible)

    def ingest(
        self,
        market_type: str,
        symbol: str,
        price: float,
        timestamp: datetime,
        receive_time: datetime | None = None,
        source: str = "aggTrade",
    ) -> None:
        receive_time = receive_time or datetime.now(UTC)
        self.received += 1
        self.basis.ingest(market_type, symbol, price, timestamp, receive_time, source)
        if (
            source in {"aggTrade", "bookTicker_mid", "orderbook_mid"}
            and (
                not self._pairs_initialized
                or symbol.upper() in self.lead_lag_eligible_symbols
            )
        ):
            self.lead_lag.ingest(market_type, symbol, price, timestamp, receive_time, source)
        self.processed += 1

    def update(self, symbol: str, window_seconds: int = 60) -> dict[str, Any]:
        update_started = time.perf_counter()
        pair = self.matcher.symbol_pair(symbol)
        if not pair or not pair.comparable:
            return {
                "symbol": symbol.upper(),
                "readiness": "unavailable",
                "reason": "pair_not_comparable",
            }
        basis = self.basis.calculate(pair)
        lead_lag_started = time.perf_counter()
        analyses = {
            window: self.lead_lag.analyze(pair, window)
            for window in self.lead_lag.WINDOWS
        }
        self.lead_lag_calculation_latency_ms = (
            time.perf_counter() - lead_lag_started
        ) * 1000
        lead_lag = dict(analyses[window_seconds])
        decisive = [
            result["leader"]
            for result in analyses.values()
            if result.get("readiness") == "ready"
            and result.get("leader") in {"spot_leads", "futures_leads", "synchronous"}
        ]
        selected_leader = lead_lag.get("leader")
        consistency = (
            decisive.count(selected_leader) / len(decisive)
            if decisive and selected_leader in decisive
            else 0.0
        )
        lead_lag["window_consistency"] = consistency
        lead_lag["consistent_windows"] = len(decisive)
        if lead_lag.get("readiness") == "ready" and (
            len(decisive) < 2 or consistency < 0.67
        ):
            lead_lag.update(
                {
                    "readiness": "partial",
                    "leader": "inconclusive",
                    "reason": "cross_window_consistency_not_met",
                }
            )
        state = self.cross_market_state(pair, basis, lead_lag)
        state["lead_lag_windows"] = analyses
        self.states[pair.symbol] = state
        self.last_snapshot = datetime.now(UTC)
        ready = sum(
            item.get("basis", {}).get("readiness") == "ready"
            for item in self.states.values()
        )
        self.initialization_state = "running" if ready else "warming_up"
        self.update_calculation_latency_ms = (time.perf_counter() - update_started) * 1000
        return state

    def analyze(self, symbol: str, window_seconds: int = 60) -> dict[str, Any]:
        if not self._pairs_initialized:
            return self._legacy_analyze(symbol, window_seconds)
        return self.update(symbol, window_seconds)

    def _legacy_analyze(self, symbol: str, window_seconds: int) -> dict[str, Any]:
        """Compatibility response for callers that have not supplied exchangeInfo."""
        symbol = symbol.upper()
        spot = list(self.lead_lag.series[("spot", symbol)])
        futures = list(self.lead_lag.series[("futures", symbol)])
        count = min(len(spot), len(futures))
        base = {
            "symbol": symbol,
            "leader": "insufficient_data",
            "lag_seconds": None,
            "confidence": 0.0,
            "correlation": None,
            "sample_count": count,
            "basis": None,
            "basis_pct": None,
        }
        if count < self._legacy_min_samples:
            return base
        spot_prices = [point.price for point in spot[-count:]]
        futures_prices = [point.price for point in futures[-count:]]
        spot_returns = [
            current / previous - 1
            for previous, current in pairwise(spot_prices)
            if previous
        ]
        futures_returns = [
            current / previous - 1
            for previous, current in pairwise(futures_prices)
            if previous
        ]
        candidates: list[tuple[float, int]] = []
        max_lag = min(5, len(spot_returns) // 3)
        for lag in range(-max_lag, max_lag + 1):
            if lag > 0:
                corr = _correlation(spot_returns[:-lag], futures_returns[lag:])
            elif lag < 0:
                corr = _correlation(spot_returns[-lag:], futures_returns[:lag])
            else:
                corr = _correlation(spot_returns, futures_returns)
            if corr is not None:
                candidates.append((corr, lag))
        if not candidates:
            return base
        correlation, lag = max(candidates, key=lambda item: abs(item[0]))
        leader = (
            "conflicting"
            if abs(correlation) < 0.35
            else ("spot_leads" if lag > 0 else ("futures_leads" if lag < 0 else "synchronized"))
        )
        intervals = [
            (current.event_time - previous.event_time).total_seconds()
            for previous, current in pairwise(spot[-count:])
        ]
        interval = median(intervals) if intervals else 0.0
        spot_price, futures_price = spot_prices[-1], futures_prices[-1]
        return {
            **base,
            "leader": leader,
            "lag_seconds": abs(lag) * interval,
            "confidence": min(95.0, abs(correlation) * 100 * min(1.0, count / 30)),
            "correlation": correlation,
            "spot_price": spot_price,
            "futures_price": futures_price,
            "basis": futures_price - spot_price,
            "basis_pct": (futures_price / spot_price - 1) * 100 if spot_price else None,
        }

    @staticmethod
    def cross_market_state(
        pair: SpotFuturesPair, basis: dict[str, Any], lead_lag: dict[str, Any]
    ) -> dict[str, Any]:
        missing = []
        if basis.get("readiness") not in {"ready", "warming_up"}:
            missing.append("basis")
        if lead_lag.get("readiness") != "ready":
            missing.append("lead_lag")
        if missing:
            description = "بيانات المقارنة غير مكتملة؛ تستمر عملية جمع العينات."
        elif lead_lag["leader"] == "spot_leads":
            description = "عوائد السوق الفوري سبقت عوائد العقود ضمن العينة الإحصائية."
        elif lead_lag["leader"] == "futures_leads":
            description = "عوائد العقود سبقت عوائد السوق الفوري ضمن العينة الإحصائية."
        else:
            description = "لا يظهر مرشح سبق حاسم بين عوائد السوقين ضمن العينة."
        return {
            "symbol": pair.symbol,
            "pair": pair.as_dict(),
            "basis": basis,
            "lead_lag": lead_lag,
            "readiness": (
                "ready"
                if basis.get("readiness") == "ready" and lead_lag.get("readiness") == "ready"
                else "warming_up"
            ),
            "state": (
                "incomplete_data"
                if missing
                else {
                    "spot_leads": "spot_leads",
                    "futures_leads": "futures_leads",
                    "synchronous": "synchronous",
                }.get(lead_lag.get("leader"), "inconclusive")
            ),
            "missing_data": missing,
            "description": description,
            "causality_warning": (
                "الارتباط الإحصائي لا يثبت السببية ولا يمثل توصية تداول."
            ),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    @staticmethod
    def describe_flow(
        spot: dict[str, Any] | None, futures: dict[str, Any] | None
    ) -> dict[str, Any]:
        spot, futures = spot or {}, futures or {}
        spot_delta, futures_delta = spot.get("delta"), futures.get("delta")
        spot_cvd, futures_cvd = spot.get("cvd"), futures.get("cvd")
        spot_rate, futures_rate = spot.get("trade_rate"), futures.get("trade_rate")
        missing = [
            label
            for label, value in (
                ("spot_delta", spot_delta),
                ("futures_delta", futures_delta),
                ("spot_cvd", spot_cvd),
                ("futures_cvd", futures_cvd),
            )
            if value is None
        ]
        if missing:
            state = "incomplete_data"
        elif (spot_delta >= 0) == (futures_delta >= 0) and (spot_cvd >= 0) == (
            futures_cvd >= 0
        ):
            state = "aligned_flow"
        elif (spot_delta >= 0) != (futures_delta >= 0) or (spot_cvd >= 0) != (
            futures_cvd >= 0
        ):
            state = "delta_cvd_divergence"
        else:
            state = "mixed"
        activity = "unavailable"
        if spot_rate is not None and futures_rate is not None:
            if futures_rate > spot_rate * 1.5:
                activity = "futures_more_active"
            elif spot_rate > futures_rate * 1.5:
                activity = "spot_more_active"
            else:
                activity = "similar_activity"
        return {
            "state": state,
            "activity_state": activity,
            "spot_delta": spot_delta,
            "futures_delta": futures_delta,
            "spot_cvd": spot_cvd,
            "futures_cvd": futures_cvd,
            "spot_trade_rate": spot_rate,
            "futures_trade_rate": futures_rate,
            "spot_buy_volume_usdt": spot.get("buy_volume"),
            "spot_sell_volume_usdt": spot.get("sell_volume"),
            "futures_buy_volume_usdt": futures.get("buy_volume"),
            "futures_sell_volume_usdt": futures.get("sell_volume"),
            "open_interest": futures.get("open_interest"),
            "funding_rate": futures.get("funding_rate"),
            "liquidations_1m": futures.get("liquidations_1m"),
            "spot_spread_bps": spot.get("spread_bps"),
            "futures_spread_bps": futures.get("spread_bps"),
            "spot_orderbook_imbalance": spot.get("imbalance"),
            "futures_orderbook_imbalance": futures.get("imbalance"),
            "missing_data": missing,
            "description": (
                "مقارنة وصفية بالقيمة الاسمية ومعدلات كل سوق؛ "
                "اختلاف بنية Spot والعقود يمنع مقارنة عدد العقود الخام مباشرة."
            ),
        }

    def diagnostics(self, pending: int = 0) -> dict[str, Any]:
        pairs = self.matcher.comparable()
        now = datetime.now(UTC)
        spot_ages = [
            (now - point.event_time).total_seconds()
            for key, point in self.basis.prices.items()
            if key[0] == "spot"
        ]
        futures_ages = [
            (now - point.event_time).total_seconds()
            for key, point in self.basis.prices.items()
            if key[0] == "futures"
        ]
        event_skews = [
            state.get("basis", {}).get("event_time_skew_seconds")
            for state in self.states.values()
            if state.get("basis", {}).get("event_time_skew_seconds") is not None
        ]
        receive_skews = [
            state.get("lead_lag", {}).get("receive_time_skew_ms")
            for state in self.states.values()
            if state.get("lead_lag", {}).get("receive_time_skew_ms") is not None
        ]
        basis_states = {
            pair.symbol: self.basis.states.get(pair.symbol, {})
            for pair in pairs
        }
        basis_ready = sum(
            state.get("readiness") == "ready" for state in basis_states.values()
        )
        basis_warming = sum(
            state.get("readiness") == "warming_up" for state in basis_states.values()
        )
        basis_stale_spot = sum(
            state.get("reason") == "spot_stale" for state in basis_states.values()
        )
        basis_stale_futures = sum(
            state.get("reason") == "futures_stale" for state in basis_states.values()
        )
        basis_timestamp_mismatch = sum(
            state.get("reason") == "source_time_skew" for state in basis_states.values()
        )
        basis_live_sources = sum(
            state.get("spot_price") is not None
            and state.get("futures_price") is not None
            and state.get("reason") not in {
                "spot_stale",
                "futures_stale",
                "source_time_skew",
            }
            for state in basis_states.values()
        )
        lead_states = {
            symbol: self.states.get(symbol, {}).get("lead_lag", {})
            for symbol in self.lead_lag_eligible_symbols
        }
        lead_ready = sum(
            state.get("readiness") == "ready" for state in lead_states.values()
        )
        lead_warming = sum(
            not state or state.get("readiness") in {"warming_up", "stale"}
            for state in lead_states.values()
        )
        lead_inconclusive = sum(
            state.get("readiness") == "partial"
            or state.get("leader") == "inconclusive"
            and state.get("sample_count", 0) >= self.lead_lag.min_samples
            for state in lead_states.values()
        )
        rejected_samples = sum(
            state
            and state.get("sample_count", 0) < self.lead_lag.min_samples
            for state in lead_states.values()
        )
        rejected_coverage = sum(
            state
            and state.get("coverage", 0) < self.lead_lag.min_coverage
            for state in lead_states.values()
        )
        stability_reasons = {
            "stability_below_threshold",
            "cross_window_consistency_not_met",
        }
        rejected_stability = sum(
            state.get("reason") in stability_reasons for state in lead_states.values()
        )

        def distribution(values: list[float]) -> dict[str, float | None]:
            clean = sorted(max(0.0, value) for value in values)
            if not clean:
                return {"p50": None, "p95": None, "max": None}

            def percentile(fraction: float) -> float:
                return clean[min(len(clean) - 1, int((len(clean) - 1) * fraction))]

            return {"p50": percentile(0.5), "p95": percentile(0.95), "max": clean[-1]}

        return {
            "engine_status": self.initialization_state,
            "initialization_state": self.initialization_state,
            "comparable_pairs_total": len(pairs),
            "basis_pairs_ready": basis_ready,
            "basis_pairs_warming_up": basis_warming,
            "basis_pairs_stale_spot": basis_stale_spot,
            "basis_pairs_stale_futures": basis_stale_futures,
            "basis_pairs_timestamp_mismatch": basis_timestamp_mismatch,
            "basis_pairs_live_sources": basis_live_sources,
            "lead_lag_eligible_pairs": len(self.lead_lag_eligible_symbols),
            "lead_lag_pairs_warming_up": lead_warming,
            "lead_lag_pairs_ready": lead_ready,
            "lead_lag_pairs_inconclusive": lead_inconclusive,
            "lead_lag_pairs_rejected_coverage": rejected_coverage,
            "lead_lag_pairs_rejected_samples": rejected_samples,
            "lead_lag_pairs_rejected_stability": rejected_stability,
            "last_spot_event_age": min(spot_ages, default=None),
            "last_futures_event_age": min(futures_ages, default=None),
            "event_time_skew_seconds": distribution(event_skews),
            "spot_source_age_seconds": distribution(spot_ages),
            "futures_source_age_seconds": distribution(futures_ages),
            "receive_time_skew_ms": distribution(receive_skews),
            "received": self.received,
            "processed": self.processed,
            "pending": pending,
            "coalesced": self.coalesced,
            "dropped": self.dropped,
            "stale_rejected": self.basis.stale_rejected + self.lead_lag.stale_rejected,
            "insufficient_samples": (
                self.basis.insufficient_samples + self.lead_lag.insufficient_samples
            ),
            "calculation_latency_ms": self.basis.calculation_latency_ms,
            "update_calculation_latency_ms": self.update_calculation_latency_ms,
            "lead_lag_calculation_latency_ms": self.lead_lag_calculation_latency_ms,
            "high_watermark": self.high_watermark,
            "queue_capacity": self.queue_capacity,
            "queue_utilization": pending / self.queue_capacity,
            "oldest_age": None,
            "storage_errors": 0,
            "last_successful_snapshot": _iso(self.last_snapshot),
        }
