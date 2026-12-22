from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from math import log1p
from statistics import median
from typing import Literal
from uuid import uuid4

from app.orderbooks.book import LocalOrderBook

ACTIVE = {"appeared", "strengthened", "weakened", "moved", "partially_filled"}
TERMINAL = {"consumed", "withdrawn", "expired", "invalidated"}


@dataclass
class LiquidityWall:
    wall_id: str
    symbol: str
    market_type: str
    side: Literal["bid", "ask"]
    price: float
    quantity: float
    notional_usdt: float
    distance_pct: float
    relative_size: float
    robust_zscore: float
    share_of_side_depth: float
    confidence: float
    first_seen: datetime
    last_seen: datetime
    lifetime_seconds: float = 0
    update_count: int = 1
    status: str = "appeared"
    evidence: list[str] = field(default_factory=list)
    data_freshness: str = "live"
    book_generation: int = 0
    invalidation_reason: str | None = None
    last_mid_price: float = 0
    terminal_at: datetime | None = None
    below_threshold_updates: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


class LiquidityEngine:
    def __init__(
        self,
        *,
        min_levels: int = 10,
        wall_zscore: float = 4.0,
        wall_relative_size: float = 4.0,
        max_distance_pct: float = 1.0,
        history_size: int = 1500,
        wall_expiry_seconds: int = 300,
    ) -> None:
        self.min_levels = min_levels
        self.wall_zscore = wall_zscore
        self.wall_relative_size = wall_relative_size
        self.max_distance_pct = max_distance_pct
        self.wall_expiry_seconds = wall_expiry_seconds
        self.walls: dict[str, LiquidityWall] = {}
        self.active_by_book: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.history: dict[tuple[str, str], deque[dict]] = defaultdict(
            lambda: deque(maxlen=history_size)
        )
        self.trades: dict[tuple[str, str], deque[dict]] = defaultdict(lambda: deque(maxlen=500))
        self.vacuums: dict[tuple[str, str], list[dict]] = {}
        self.shifts: dict[tuple[str, str], dict] = {}
        self.slippage: dict[tuple[str, str], dict] = {}
        self.last_results: dict[tuple[str, str], dict] = {}
        self.events: deque[dict] = deque(maxlen=10_000)
        self.received = 0
        self.processed = 0
        self.dropped = 0
        self.stale_results = 0
        self.processing_latency_ms = 0.0
        self.last_update: datetime | None = None
        self._last_purge = datetime.now(UTC)
        self.max_in_memory_walls = 10_000

    def observe_trade(
        self,
        market_type: str,
        symbol: str,
        price: float,
        quantity: float,
        event_time: datetime,
    ) -> None:
        self.trades[(market_type, symbol.upper())].append(
            {"price": price, "quantity": quantity, "time": event_time}
        )

    def invalidate(self, market_type: str, symbol: str, reason: str) -> None:
        key = (market_type, symbol.upper())
        now = datetime.now(UTC)
        for wall_id in list(self.active_by_book[key]):
            wall = self.walls[wall_id]
            self._transition(wall, "invalidated", now, f"invalidated_by_{reason}")
        self.active_by_book[key].clear()
        previous = self.last_results.get(key)
        if previous:
            previous["walls"] = self.walls_for(*key)
            previous["data_freshness"] = "stale"
            previous["stale_reason"] = reason
            self.stale_results += 1

    def analyze(self, book: LocalOrderBook, *, metrics=None) -> dict:
        started = datetime.now(UTC)
        self.received += 1
        key = (book.market_type, book.symbol)
        if book.status != "synchronized":
            self.invalidate(*key, reason=book.status)
            return self._empty(key, f"book_{book.status}")
        bids, asks = dict(book.bids), dict(book.asks)
        if len(bids) < self.min_levels or len(asks) < self.min_levels:
            return self._empty(key, "insufficient_levels")
        metrics = metrics or book.metrics()
        if metrics is None:
            return self._empty(key, "metrics_unavailable")
        now = datetime.now(UTC)
        generation = book.connection_generation
        active = self.active_by_book[key]
        for wall_id in list(active):
            wall = self.walls[wall_id]
            if wall.book_generation != generation:
                self._transition(wall, "invalidated", now, "invalidated_by_resync")
                active.discard(wall_id)

        candidates: list[dict] = []
        for side, source in (("bid", bids), ("ask", asks)):
            candidates.extend(self._wall_candidates(side, source, metrics.mid_price, generation))
        self._match_walls(key, candidates, metrics.mid_price, now, generation, bids, asks)
        self._expire(key, now)
        self._purge_terminal(now)
        vacuum = self._vacuum(book, metrics.mid_price, now)
        shift = self._shift(key, metrics, now)
        slippage = self._slippage(book, metrics.mid_price)
        walls = self.walls_for(*key, active_only=False)
        result = {
            "market_type": key[0],
            "symbol": key[1],
            "walls": walls,
            "vacuum": vacuum,
            "shift": shift,
            "slippage": slippage,
            "data_freshness": "live",
            "book_generation": generation,
            "updated_at": now.isoformat(),
        }
        self.vacuums[key], self.shifts[key], self.slippage[key] = vacuum, shift, slippage
        self.last_results[key] = result
        self.processed += 1
        self.last_update = now
        self.processing_latency_ms = (datetime.now(UTC) - started).total_seconds() * 1000
        return result

    def _empty(self, key: tuple[str, str], reason: str) -> dict:
        previous = self.last_results.get(key)
        if previous:
            return {**previous, "data_freshness": "stale", "stale_reason": reason}
        return {
            "market_type": key[0],
            "symbol": key[1],
            "walls": [],
            "vacuum": [],
            "shift": None,
            "slippage": {},
            "data_freshness": "unavailable",
            "stale_reason": reason,
        }

    def _wall_candidates(
        self,
        side: str,
        source: dict[Decimal, Decimal],
        mid: float,
        generation: int,
    ) -> list[dict]:
        ordered = sorted(source, reverse=side == "bid")[:100]
        notionals = [float(price * source[price]) for price in ordered]
        if len(notionals) < self.min_levels:
            return []
        center = median(notionals)
        mad = median(abs(value - center) for value in notionals)
        total = sum(notionals)
        result = []
        for price, notional in zip(ordered, notionals, strict=True):
            zscore = 0.6745 * (notional - center) / mad if mad else 0.0
            relative = notional / center if center else 0.0
            share = notional / total if total else 0.0
            distance = abs(float(price) / mid - 1) * 100
            if (
                zscore < self.wall_zscore
                or relative < self.wall_relative_size
                or share < 0.05
                or distance > self.max_distance_pct
            ):
                continue
            confidence = min(
                99.0,
                30
                + min(25, zscore * 4)
                + min(20, relative * 2)
                + min(15, share * 100)
                + max(0, 10 - distance * 10),
            )
            result.append(
                {
                    "side": side,
                    "price": price,
                    "quantity": source[price],
                    "notional": notional,
                    "distance": distance,
                    "relative": relative,
                    "zscore": zscore,
                    "share": share,
                    "confidence": confidence,
                    "generation": generation,
                }
            )
        return result

    def _match_walls(
        self,
        key: tuple[str, str],
        candidates: list[dict],
        mid: float,
        now: datetime,
        generation: int,
        bids: dict[Decimal, Decimal],
        asks: dict[Decimal, Decimal],
    ) -> None:
        active = self.active_by_book[key]
        tick = self._tick_size(bids, asks)
        unmatched = set(active)
        matched: set[str] = set()
        for candidate in candidates:
            possible = [
                self.walls[wall_id]
                for wall_id in unmatched
                if self.walls[wall_id].side == candidate["side"]
                and abs(Decimal(str(self.walls[wall_id].price)) - candidate["price"]) <= tick * 2
                and (now - self.walls[wall_id].last_seen).total_seconds() <= 5
            ]
            wall = min(
                possible,
                key=lambda item: abs(Decimal(str(item.price)) - candidate["price"]),
                default=None,
            )
            if wall is None:
                wall = LiquidityWall(
                    wall_id=uuid4().hex,
                    symbol=key[1],
                    market_type=key[0],
                    side=candidate["side"],
                    price=float(candidate["price"]),
                    quantity=float(candidate["quantity"]),
                    notional_usdt=candidate["notional"],
                    distance_pct=candidate["distance"],
                    relative_size=candidate["relative"],
                    robust_zscore=candidate["zscore"],
                    share_of_side_depth=candidate["share"],
                    confidence=candidate["confidence"],
                    first_seen=now,
                    last_seen=now,
                    evidence=self._evidence(candidate),
                    book_generation=generation,
                    last_mid_price=mid,
                )
                self.walls[wall.wall_id] = wall
                active.add(wall.wall_id)
                self._record_event(wall)
            else:
                unmatched.discard(wall.wall_id)
                old_notional, old_price = wall.notional_usdt, wall.price
                touched = self._trade_touched(key, wall.price, tick, wall.last_seen, now)
                if float(candidate["price"]) != old_price:
                    status = "moved"
                elif candidate["notional"] >= old_notional * 1.1:
                    status = "strengthened"
                elif candidate["notional"] <= old_notional * 0.9:
                    status = "partially_filled" if touched else "weakened"
                else:
                    status = wall.status
                wall.price = float(candidate["price"])
                wall.quantity = float(candidate["quantity"])
                wall.notional_usdt = candidate["notional"]
                wall.distance_pct = candidate["distance"]
                wall.relative_size = candidate["relative"]
                wall.robust_zscore = candidate["zscore"]
                wall.share_of_side_depth = candidate["share"]
                wall.confidence = candidate["confidence"]
                wall.last_seen = now
                wall.last_mid_price = mid
                wall.lifetime_seconds = (now - wall.first_seen).total_seconds()
                wall.update_count += 1
                wall.evidence = self._evidence(candidate)
                wall.below_threshold_updates = 0
                if status != wall.status:
                    self._transition(wall, status, now)
            matched.add(wall.wall_id)

        for wall_id in unmatched:
            wall = self.walls[wall_id]
            source = bids if wall.side == "bid" else asks
            wall_price = Decimal(str(wall.price))
            remaining_quantity = source.get(wall_price)
            if remaining_quantity is not None and remaining_quantity > 0:
                wall.below_threshold_updates += 1
                wall.quantity = float(remaining_quantity)
                wall.notional_usdt = float(wall_price * remaining_quantity)
                wall.last_seen = now
                wall.lifetime_seconds = (now - wall.first_seen).total_seconds()
                if wall.status != "weakened":
                    self._transition(
                        wall,
                        "weakened",
                        now,
                        "level_remains_below_wall_threshold",
                    )
                if wall.below_threshold_updates >= 5:
                    self._transition(
                        wall,
                        "expired",
                        now,
                        "below_wall_threshold_for_five_samples",
                    )
                    active.discard(wall_id)
                continue
            touched = self._trade_touched(key, wall.price, tick, wall.last_seen, now)
            crossed = mid >= wall.price if wall.side == "ask" else mid <= wall.price
            if touched and crossed:
                self._transition(wall, "consumed", now, "trades_crossed_wall_level")
            elif touched:
                self._transition(wall, "partially_filled", now, "trades_touched_wall_level")
                continue
            else:
                self._transition(wall, "withdrawn", now, "liquidity_removed_before_touch")
            active.discard(wall_id)

    def _transition(
        self, wall: LiquidityWall, status: str, now: datetime, reason: str | None = None
    ) -> None:
        if wall.status == status and reason == wall.invalidation_reason:
            return
        wall.status = status
        wall.last_seen = now
        wall.lifetime_seconds = (now - wall.first_seen).total_seconds()
        wall.update_count += 1
        wall.invalidation_reason = reason
        if status in TERMINAL:
            wall.terminal_at = now
        self._record_event(wall)

    def _record_event(self, wall: LiquidityWall) -> None:
        self.events.append({"event_time": datetime.now(UTC), **wall.as_dict()})

    def _trade_touched(
        self,
        key: tuple[str, str],
        price: float,
        tick: Decimal,
        start: datetime,
        end: datetime,
    ) -> bool:
        tolerance = float(tick * 2)
        return any(
            start <= trade["time"] <= end and abs(trade["price"] - price) <= tolerance
            for trade in self.trades[key]
        )

    @staticmethod
    def _tick_size(bids: dict[Decimal, Decimal], asks: dict[Decimal, Decimal]) -> Decimal:
        gaps = []
        for prices in (sorted(bids, reverse=True)[:20], sorted(asks)[:20]):
            gaps.extend(abs(prices[index] - prices[index - 1]) for index in range(1, len(prices)))
        positive = [gap for gap in gaps if gap > 0]
        return median(positive) if positive else Decimal("0.00000001")

    @staticmethod
    def _evidence(candidate: dict) -> list[str]:
        return [
            f"notional_usdt={candidate['notional']:.2f}",
            f"robust_zscore={candidate['zscore']:.2f}",
            f"relative_size={candidate['relative']:.2f}",
            f"share_of_side_depth={candidate['share']:.4f}",
            f"distance_pct={candidate['distance']:.4f}",
        ]

    def _expire(self, key: tuple[str, str], now: datetime) -> None:
        for wall_id in list(self.active_by_book[key]):
            wall = self.walls[wall_id]
            if (now - wall.last_seen).total_seconds() > self.wall_expiry_seconds:
                self._transition(wall, "expired", now, "tracking_timeout")
                self.active_by_book[key].discard(wall_id)

    def _purge_terminal(self, now: datetime) -> None:
        if (now - self._last_purge).total_seconds() < 10:
            return
        self._last_purge = now
        removable = sorted(
            (
                wall
                for wall in self.walls.values()
                if wall.status in TERMINAL and wall.terminal_at is not None
            ),
            key=lambda wall: wall.terminal_at or now,
        )
        expired_ids = {
            wall.wall_id
            for wall in removable
            if wall.terminal_at and (now - wall.terminal_at).total_seconds() > 600
        }
        excess = max(0, len(self.walls) - self.max_in_memory_walls)
        expired_ids.update(wall.wall_id for wall in removable[:excess])
        for wall_id in expired_ids:
            self.walls.pop(wall_id, None)

    def _vacuum(self, book: LocalOrderBook, mid: float, now: datetime) -> list[dict]:
        result = []
        for direction, source, reverse in (
            ("below", book.bids, True),
            ("above", book.asks, False),
        ):
            prices = sorted(source, reverse=reverse)[:80]
            if len(prices) < self.min_levels:
                continue
            notionals = [float(price * source[price]) for price in prices]
            tick_size = min(
                (
                    abs(float(prices[index] - prices[index - 1]))
                    for index in range(1, len(prices))
                    if prices[index] != prices[index - 1]
                ),
                default=0.0,
            )
            gaps = [
                abs(float(prices[index] / prices[index - 1] - 1)) * 100
                for index in range(1, len(prices))
            ]
            normal_gap = median(gaps)
            normal_liquidity = median(notionals)
            for index, width in enumerate(gaps, 1):
                inside = notionals[index]
                neighbors = sum(notionals[max(0, index - 2) : index + 3]) - inside
                if width <= max(normal_gap * 3, 0.02) or inside >= normal_liquidity * 0.5:
                    continue
                start, end = sorted((float(prices[index - 1]), float(prices[index])))
                gap_ratio = width / max(normal_gap, 0.001)
                weakness_ratio = inside / max(neighbors, 0.01)
                # Median-based inputs are robust to individual oversized levels.
                # A smooth log transform avoids the former hard saturation at 100.
                log_gap = log1p(max(0.0, gap_ratio - 3))
                gap_strength = log_gap / (1 + log_gap)
                liquidity_weakness = 1 - min(1.0, weakness_ratio)
                score = min(99.0, 45 + gap_strength * 35 + liquidity_weakness * 20)
                result.append(
                    {
                        "vacuum_id": uuid4().hex,
                        "symbol": book.symbol,
                        "market_type": book.market_type,
                        "direction": direction,
                        "start_price": start,
                        "end_price": end,
                        "tick_size": tick_size,
                        "width_pct": width,
                        "liquidity_inside_usdt": inside,
                        "neighboring_liquidity_usdt": neighbors,
                        "vacuum_score": score,
                        "estimated_crossing_cost": inside + neighbors * 0.25,
                        "confidence": min(95.0, score * 0.9),
                        "detected_at": now,
                        "expires_at": now + timedelta(seconds=30),
                        "data_quality": "good",
                        "evidence": [
                            f"gap_vs_median={width / max(normal_gap, 0.001):.2f}",
                            f"inside_vs_median={inside / max(normal_liquidity, 0.01):.2f}",
                        ],
                    }
                )
        return result

    def _shift(self, key: tuple[str, str], metrics, now: datetime) -> dict:
        current = {
            "time": now,
            "bid": metrics.bid_depth_usdt["1.00%"],
            "ask": metrics.ask_depth_usdt["1.00%"],
            "spread_bps": metrics.spread_bps,
            "imbalance": metrics.depth_imbalance["1.00%"],
        }
        history = self.history[key]
        history.append(current)
        windows = {}
        for seconds in (10, 30, 60, 300):
            samples = [item for item in history if item["time"] >= now - timedelta(seconds=seconds)]
            old = samples[0] if samples else current
            bid_change = current["bid"] - old["bid"]
            ask_change = current["ask"] - old["ask"]
            bid_added, ask_added = max(0, bid_change), max(0, ask_change)
            bid_removed, ask_removed = abs(min(0, bid_change)), abs(min(0, ask_change))
            net_bid, net_ask = bid_change, ask_change
            total_shift = net_bid - net_ask
            confidence = min(95.0, len(samples) * 5)
            if len(samples) < 3:
                classification = "insufficient_data"
            elif total_shift > max(current["bid"], 1) * 0.05:
                classification = "liquidity_shift_toward_buy"
            elif total_shift < -max(current["ask"], 1) * 0.05:
                classification = "liquidity_shift_toward_sell"
            elif bid_change > 0:
                classification = "bid_liquidity_increasing"
            elif bid_change < 0:
                classification = "bid_liquidity_withdrawing"
            elif ask_change > 0:
                classification = "ask_liquidity_increasing"
            elif ask_change < 0:
                classification = "ask_liquidity_withdrawing"
            else:
                classification = "balanced"
            windows[str(seconds)] = {
                "bid_liquidity_added": bid_added,
                "bid_liquidity_removed": bid_removed,
                "ask_liquidity_added": ask_added,
                "ask_liquidity_removed": ask_removed,
                "net_bid_liquidity_change": net_bid,
                "net_ask_liquidity_change": net_ask,
                "total_liquidity_shift": total_shift,
                "spread_change_bps": current["spread_bps"] - old["spread_bps"],
                "spread_state": (
                    "expansion"
                    if current["spread_bps"] > old["spread_bps"]
                    else "compression"
                    if current["spread_bps"] < old["spread_bps"]
                    else "unchanged"
                ),
                "depth_imbalance_change": current["imbalance"] - old["imbalance"],
                "wall_turnover": 0,
                "liquidity_withdrawal_rate": ((bid_removed + ask_removed) / max(seconds, 1)),
                "classification": classification,
                "confidence": confidence,
                "supporting_metrics": [f"total_shift={total_shift:.2f}"],
                "contradicting_metrics": [],
                "sample_count": len(samples),
                "time_window_seconds": seconds,
                "data_freshness": "live",
            }
        return {"windows": windows, "updated_at": now.isoformat()}

    @staticmethod
    def _slippage(book: LocalOrderBook, mid: float) -> dict:
        sides = (
            ("buy", book.asks, sorted(book.asks)),
            ("sell", book.bids, sorted(book.bids, reverse=True)),
        )
        available_by_side = {
            action: sum(float(price * quantity) for price, quantity in source.items())
            for action, source, _ in sides
        }
        result = {}
        for size in (1000, 5000, 10_000, 50_000):
            result[str(size)] = {}
            for action, source, prices in sides:
                remaining, spent, base, levels = float(size), 0.0, 0.0, 0
                for price in prices:
                    level = float(price * source[price])
                    used = min(remaining, level)
                    spent += used
                    base += used / float(price)
                    remaining -= used
                    levels += 1
                    if remaining <= 0:
                        break
                insufficient = remaining > 0
                average = spent / base if base else None
                slippage_pct = abs(average / mid - 1) * 100 if average else None
                result[str(size)][action] = {
                    "average_execution_price": average,
                    "slippage_pct": slippage_pct,
                    "levels_consumed": levels,
                    "available_depth": available_by_side[action],
                    "insufficient_depth": insufficient,
                }
        return result

    def walls_for(
        self,
        market_type: str,
        symbol: str,
        *,
        active_only: bool = False,
    ) -> list[dict]:
        rows = [
            wall.as_dict()
            for wall in self.walls.values()
            if (wall.market_type, wall.symbol) == (market_type, symbol.upper())
            and (not active_only or wall.status in ACTIVE)
        ]
        return sorted(rows, key=lambda row: row["last_seen"], reverse=True)

    def diagnostics(self) -> dict:
        active = sum(wall.status in ACTIVE for wall in self.walls.values())
        stale = sum(wall.data_freshness != "live" for wall in self.walls.values())
        return {
            "liquidity_engine_status": "healthy" if self.last_update else "starting",
            "liquidity_events_received": self.received,
            "liquidity_events_processed": self.processed,
            "liquidity_events_dropped": self.dropped,
            "analysis_latency": self.processing_latency_ms,
            "active_walls": active,
            "tracked_walls": len(self.walls),
            "stale_walls": stale,
            "vacuum_count": sum(len(items) for items in self.vacuums.values()),
            "stale_results": self.stale_results,
            "last_liquidity_update": self.last_update.isoformat() if self.last_update else None,
        }
