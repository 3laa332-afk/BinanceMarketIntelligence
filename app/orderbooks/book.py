from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from math import log
from typing import Literal

D = Decimal


@dataclass
class OrderBookDelta:
    market_type: str
    symbol: str
    first_update_id: int
    final_update_id: int
    previous_update_id: int | None
    bids: list[tuple[str, str]]
    asks: list[tuple[str, str]]
    event_time: datetime
    receive_time: datetime


@dataclass
class OrderBookMetrics:
    best_bid: float
    best_ask: float
    mid_price: float
    spread: float
    spread_pct: float
    spread_bps: float
    microprice: float
    weighted_mid: float
    bid_depth_usdt: dict[str, float]
    ask_depth_usdt: dict[str, float]
    bid_ask_ratio: dict[str, float | None]
    depth_imbalance: dict[str, float]
    book_slope: float | None
    slippage: dict[str, dict[str, float | str]]
    calculated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def as_dict(self) -> dict:
        return asdict(self)


class SequenceGap(Exception):
    pass


class StartupAlignment(Exception):
    pass


class LocalOrderBook:
    def __init__(self, market_type: str, symbol: str, max_levels: int = 1000) -> None:
        self.market_type = market_type
        self.symbol = symbol.upper()
        self.max_levels = max_levels
        self.bids: dict[Decimal, Decimal] = {}
        self.asks: dict[Decimal, Decimal] = {}
        self.buffer: list[OrderBookDelta] = []
        self.status = "initializing"
        self.last_update_id: int | None = None
        self.last_snapshot_at: datetime | None = None
        self.last_update_at: datetime | None = None
        self.resync_count = 0
        self.gap_count = 0
        self.startup_alignments = 0
        self.validation_updates = 0
        self.snapshot_last_update_id: int | None = None
        self.connection_generation = 0
        self.websocket_group: str | None = None
        self.last_gap_reason: str | None = None

    def buffer_delta(self, delta: OrderBookDelta) -> None:
        self.status = "buffering"
        self.buffer.append(delta)
        if len(self.buffer) > 10_000:
            self.buffer = self.buffer[-10_000:]

    def load_snapshot(
        self, last_update_id: int, bids: list[list[str]], asks: list[list[str]]
    ) -> None:
        self.bids = {D(price): D(qty) for price, qty in bids if D(qty) != 0}
        self.asks = {D(price): D(qty) for price, qty in asks if D(qty) != 0}
        self.last_update_id = int(last_update_id)
        self.snapshot_last_update_id = int(last_update_id)
        self.last_snapshot_at = datetime.now(UTC)
        self.validation_updates = 0
        self._align_buffer()
        self._trim()

    def _align_buffer(self) -> bool:
        if self.snapshot_last_update_id is None:
            return False
        snapshot_id = self.snapshot_last_update_id
        if self.market_type == "spot":
            pending = [item for item in self.buffer if item.final_update_id > snapshot_id]
            target = snapshot_id + 1
        else:
            # USD-M explicitly discards u < lastUpdateId and bridges lastUpdateId.
            pending = [item for item in self.buffer if item.final_update_id >= snapshot_id]
            target = snapshot_id
        if not pending:
            self.buffer = []
            self.status = "buffering"
            return False
        first_index = next(
            (
                index
                for index, item in enumerate(pending)
                if item.first_update_id <= target <= item.final_update_id
            ),
            None,
        )
        if first_index is None:
            self.buffer = pending
            if pending[0].first_update_id > target:
                self.startup_alignments += 1
                self.status = "resyncing"
                self.last_gap_reason = "snapshot_older_than_first_buffered_event"
                raise StartupAlignment(self.last_gap_reason)
            self.status = "buffering"
            return False
        replay = pending[first_index:]
        self.buffer = []
        first = replay.pop(0)
        self._apply_levels(first)
        self.validation_updates = 1
        self.status = "validating"
        for delta in replay:
            self.apply(delta)
        return True

    def apply(self, delta: OrderBookDelta, initial: bool = False) -> bool:
        if self.last_update_id is None:
            self.buffer_delta(delta)
            return False
        if delta.final_update_id <= self.last_update_id:
            return False
        expected = self.last_update_id + 1
        if self.market_type == "futures":
            valid_sequence = delta.previous_update_id == self.last_update_id
            reason = "futures_pu_discontinuity"
        else:
            valid_sequence = delta.first_update_id <= expected
            reason = "spot_update_id_gap"
        if not valid_sequence:
            self.gap_count += 1
            self.status = "resyncing"
            self.last_gap_reason = reason
            raise SequenceGap(
                f"{reason}:expected={expected},U={delta.first_update_id},u={delta.final_update_id},"
                f"pu={delta.previous_update_id}"
            )
        self._apply_levels(delta)
        self.validation_updates += 1
        self.status = "synchronized" if self.validation_updates >= 3 else "validating"
        return True

    def _apply_levels(self, delta: OrderBookDelta) -> None:
        self._apply_side(self.bids, delta.bids)
        self._apply_side(self.asks, delta.asks)
        self.last_update_id = delta.final_update_id
        self.last_update_at = delta.receive_time
        self._trim()

    def reset_for_generation(self, generation: int, group: str | None) -> None:
        self.bids.clear()
        self.asks.clear()
        self.buffer.clear()
        self.status = "initializing"
        self.last_update_id = None
        self.snapshot_last_update_id = None
        self.validation_updates = 0
        self.connection_generation = generation
        self.websocket_group = group

    @staticmethod
    def _apply_side(side: dict[Decimal, Decimal], levels: list[tuple[str, str]]) -> None:
        for price_text, quantity_text in levels:
            price, quantity = D(price_text), D(quantity_text)
            if quantity == 0:
                side.pop(price, None)
            else:
                side[price] = quantity

    def _trim(self) -> None:
        if len(self.bids) > self.max_levels:
            keep = sorted(self.bids, reverse=True)[: self.max_levels]
            self.bids = {price: self.bids[price] for price in keep}
        if len(self.asks) > self.max_levels:
            keep = sorted(self.asks)[: self.max_levels]
            self.asks = {price: self.asks[price] for price in keep}

    def levels(self, side: Literal["bids", "asks"], limit: int = 50) -> list[list[str]]:
        source = self.bids if side == "bids" else self.asks
        prices = sorted(source, reverse=side == "bids")[:limit]
        return [[str(price), str(source[price])] for price in prices]

    def metrics(
        self,
        bands: tuple[float, ...] = (0.1, 0.25, 0.5, 1.0),
        test_sizes: tuple[int, ...] = (1000, 5000, 10_000, 50_000),
    ) -> OrderBookMetrics | None:
        if self.status != "synchronized" or not self.bids or not self.asks:
            return None
        bid_prices = sorted(self.bids, reverse=True)
        ask_prices = sorted(self.asks)
        best_bid, best_ask = bid_prices[0], ask_prices[0]
        mid = (best_bid + best_ask) / 2
        spread = best_ask - best_bid
        bid_qty, ask_qty = self.bids[best_bid], self.asks[best_ask]
        micro = (best_ask * bid_qty + best_bid * ask_qty) / (bid_qty + ask_qty)
        bid_depth: dict[str, float] = {}
        ask_depth: dict[str, float] = {}
        ratio: dict[str, float | None] = {}
        imbalance: dict[str, float] = {}
        for band in bands:
            fraction = D(str(band)) / 100
            bid = sum(
                price * qty for price, qty in self.bids.items() if price >= mid * (1 - fraction)
            )
            ask = sum(
                price * qty for price, qty in self.asks.items() if price <= mid * (1 + fraction)
            )
            key = f"{band:.2f}%"
            bid_depth[key], ask_depth[key] = float(bid), float(ask)
            ratio[key] = float(bid / ask) if ask else None
            imbalance[key] = float((bid - ask) / (bid + ask)) if bid + ask else 0
        total_bid = D(str(bid_depth[f"{bands[-1]:.2f}%"]))
        total_ask = D(str(ask_depth[f"{bands[-1]:.2f}%"]))
        weighted_mid = (best_ask * total_bid + best_bid * total_ask) / (total_bid + total_ask)
        near_bids = bid_prices[:20]
        near_asks = ask_prices[:20]
        distances = [abs(float(price / mid - 1)) for price in [*near_bids, *near_asks] if price > 0]
        notionals = [
            float(price * (self.bids.get(price) or self.asks.get(price) or 0))
            for price in [*near_bids, *near_asks]
        ]
        slope = None
        if distances and sum(distances):
            slope = sum(log(1 + value) for value in notionals) / sum(distances)
        slippage = {
            str(size): {
                "buy": self._slippage("asks", D(size), mid, ask_prices),
                "sell": self._slippage("bids", D(size), mid, bid_prices),
            }
            for size in test_sizes
        }
        return OrderBookMetrics(
            best_bid=float(best_bid),
            best_ask=float(best_ask),
            mid_price=float(mid),
            spread=float(spread),
            spread_pct=float(spread / mid * 100),
            spread_bps=float(spread / mid * 10_000),
            microprice=float(micro),
            weighted_mid=float(weighted_mid),
            bid_depth_usdt=bid_depth,
            ask_depth_usdt=ask_depth,
            bid_ask_ratio=ratio,
            depth_imbalance=imbalance,
            book_slope=slope,
            slippage=slippage,
        )

    def _slippage(
        self,
        side: Literal["bids", "asks"],
        notional: Decimal,
        mid: Decimal,
        ordered_prices: list[Decimal] | None = None,
    ) -> float | str:
        source = self.asks if side == "asks" else self.bids
        prices = ordered_prices or sorted(source, reverse=side == "bids")
        remaining, base, spent = notional, D(0), D(0)
        for price in prices:
            level_value = price * source[price]
            used = min(remaining, level_value)
            base += used / price
            spent += used
            remaining -= used
            if remaining <= 0:
                average = spent / base
                return float(abs(average / mid - 1) * 10_000)
        return "insufficient_depth"

    def state(self) -> dict:
        age = (
            (datetime.now(UTC) - self.last_update_at).total_seconds()
            if self.last_update_at
            else None
        )
        return {
            "market_type": self.market_type,
            "symbol": self.symbol,
            "status": self.status,
            "last_update_id": self.last_update_id,
            "last_snapshot": self.last_snapshot_at.isoformat() if self.last_snapshot_at else None,
            "last_update": self.last_update_at.isoformat() if self.last_update_at else None,
            "age_seconds": age,
            "resync_count": self.resync_count,
            "sequence_gaps": self.gap_count,
            "true_sequence_gaps": self.gap_count,
            "startup_alignments": self.startup_alignments,
            "validation_updates": self.validation_updates,
            "snapshot_last_update_id": self.snapshot_last_update_id,
            "websocket_group": self.websocket_group,
            "connection_generation": self.connection_generation,
            "last_gap_reason": self.last_gap_reason,
            "levels": {"bids": len(self.bids), "asks": len(self.asks)},
        }
