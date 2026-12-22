from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.models.market import (
    BestBidAsk,
    Candle,
    LiquidationEvent,
    MarkPrice,
    NormalizedTrade,
    utc_from_ms,
)


def normalize_message(payload: dict[str, Any], market_type: str) -> object | None:
    data = payload.get("data", payload)
    event = data.get("e")
    now = datetime.now(UTC)
    receive_time = payload.get("_bmi_receive_time", now)
    timestamp = data.get("E") or data.get("T")
    common = {
        "market_type": market_type,
        "symbol": str(data.get("s", "")).upper(),
        "event_time": utc_from_ms(timestamp) if timestamp else receive_time,
        "receive_time": receive_time,
        "source": f"binance_{market_type}_websocket",
    }
    if event == "aggTrade":
        price, qty = float(data["p"]), float(data["q"])
        return NormalizedTrade(
            **common,
            trade_id=int(data["a"]),
            price=price,
            quantity=qty,
            quote_quantity=price * qty,
            side="sell" if data["m"] else "buy",
            trade_count=int(data.get("_bmi_trade_count", 1)),
            max_quote_quantity=float(data.get("_bmi_max_quote", price * qty)),
        )
    if event == "bookTicker" or (not event and {"b", "B", "a", "A"} <= data.keys()):
        return BestBidAsk(
            **common,
            bid_price=float(data["b"]),
            bid_quantity=float(data["B"]),
            ask_price=float(data["a"]),
            ask_quantity=float(data["A"]),
        )
    if event == "kline":
        k = data["k"]
        return Candle(
            **common,
            interval=k["i"],
            open_time=utc_from_ms(k["t"]),
            close_time=utc_from_ms(k["T"]),
            open=float(k["o"]),
            high=float(k["h"]),
            low=float(k["l"]),
            close=float(k["c"]),
            volume=float(k["v"]),
            quote_volume=float(k["q"]),
            closed=bool(k["x"]),
        )
    if event == "markPriceUpdate":
        return MarkPrice(
            **common,
            mark_price=float(data["p"]),
            index_price=float(data["i"]),
            funding_rate=float(data["r"]),
            next_funding_time=utc_from_ms(data["T"]),
        )
    if event == "forceOrder":
        order = data["o"]
        common["symbol"] = str(order["s"]).upper()
        side = str(order.get("S", "")).lower()
        average_price = float(order.get("ap") or 0)
        order_price = float(order.get("p") or 0)
        filled_quantity = float(order.get("z") or 0)
        quantity = float(order.get("q") or 0)
        effective_price = average_price or order_price
        # A SELL liquidation order closes a long position; BUY closes a short.
        position_side = {"sell": "long", "buy": "short"}.get(side, "unknown")
        return LiquidationEvent(
            **common,
            liquidation_id=f"{common['symbol']}:{data.get('E', 0)}:{order.get('T', 0)}",
            side=side,
            liquidated_position_side=position_side,
            price=order_price or effective_price,
            average_price=average_price or None,
            quantity=quantity,
            filled_quantity=filled_quantity,
            quote_quantity=effective_price * (filled_quantity or quantity),
            order_status=str(order.get("X", "UNKNOWN")),
            time_in_force=order.get("f"),
            trade_time=utc_from_ms(order.get("T")) if order.get("T") else None,
        )
    return None
