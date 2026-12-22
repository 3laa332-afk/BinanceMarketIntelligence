from __future__ import annotations

from dataclasses import dataclass

from app.models.market import BestBidAsk, OrderBookUpdate


class SequenceGap(ValueError):
    pass


@dataclass
class OrderBookMetrics:
    spread: float
    spread_bps: float
    imbalance: float
    microprice: float
    bid_depth: float
    ask_depth: float


class LocalOrderBook:
    def __init__(self) -> None:
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.last_update_id: int | None = None
        self.requires_resync = True

    def snapshot(self, last_update_id: int, bids: list, asks: list) -> None:
        self.bids = {float(p): float(q) for p, q in bids if float(q)}
        self.asks = {float(p): float(q) for p, q in asks if float(q)}
        self.last_update_id = last_update_id
        self.requires_resync = False

    def update(self, event: OrderBookUpdate) -> None:
        if self.last_update_id is None or event.first_update_id > self.last_update_id + 1:
            self.requires_resync = True
            raise SequenceGap("order book sequence gap; REST snapshot required")
        if event.final_update_id <= self.last_update_id:
            return
        for side, changes in ((self.bids, event.bids), (self.asks, event.asks)):
            for price, qty in changes:
                if qty == 0:
                    side.pop(price, None)
                else:
                    side[price] = qty
        self.last_update_id = event.final_update_id

    def metrics(self) -> OrderBookMetrics | None:
        if not self.bids or not self.asks:
            return None
        bid, ask = max(self.bids), min(self.asks)
        bid_qty, ask_qty = self.bids[bid], self.asks[ask]
        total = bid_qty + ask_qty
        return OrderBookMetrics(
            spread=ask - bid,
            spread_bps=(ask - bid) / ((ask + bid) / 2) * 10_000,
            imbalance=(bid_qty - ask_qty) / total if total else 0,
            microprice=(ask * bid_qty + bid * ask_qty) / total if total else (ask + bid) / 2,
            bid_depth=sum(p * q for p, q in self.bids.items()),
            ask_depth=sum(p * q for p, q in self.asks.items()),
        )


def best_bid_ask_metrics(book: BestBidAsk) -> OrderBookMetrics:
    total = book.bid_quantity + book.ask_quantity
    return OrderBookMetrics(
        spread=book.spread,
        spread_bps=book.spread_bps,
        imbalance=(book.bid_quantity - book.ask_quantity) / total if total else 0,
        microprice=(book.ask_price * book.bid_quantity + book.bid_price * book.ask_quantity) / total
        if total
        else (book.bid_price + book.ask_price) / 2,
        bid_depth=book.bid_price * book.bid_quantity,
        ask_depth=book.ask_price * book.ask_quantity,
    )
