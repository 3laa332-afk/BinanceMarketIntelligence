from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import zlib
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import websockets

logger = logging.getLogger(__name__)

LOSSLESS_STREAMS = {"forceOrder", "aggTrade", "trade", "depthUpdate"}
LATEST_STREAMS = {"bookTicker", "markPriceUpdate", "kline"}


class WebSocketManager:
    def __init__(
        self,
        handler: Callable[[dict, str], Awaitable[None]],
        queue_size: int = 10_000,
        individual_trade_handler: Callable[[dict, str], Awaitable[None]] | None = None,
    ) -> None:
        self.handler = handler
        self.individual_trade_handler = individual_trade_handler
        self.critical_queue: asyncio.Queue[tuple[dict, str]] = asyncio.Queue(
            maxsize=max(100, queue_size // 10)
        )
        self.trade_queue: asyncio.Queue[tuple[dict, str]] = asyncio.Queue(maxsize=queue_size)
        self.depth_queue: asyncio.Queue[tuple[dict, str]] = asyncio.Queue(maxsize=queue_size)
        self.depth_queues = [self.depth_queue] + [
            asyncio.Queue(maxsize=queue_size) for _ in range(3)
        ]
        self.derivatives_queue: asyncio.Queue[tuple[dict, str]] = asyncio.Queue(
            maxsize=max(100, queue_size // 2)
        )
        self.candle_queue: asyncio.Queue[tuple[dict, str]] = asyncio.Queue(
            maxsize=max(100, queue_size // 2)
        )
        self.light_queue: asyncio.Queue[tuple[dict, str]] = asyncio.Queue(
            maxsize=max(100, queue_size // 2)
        )
        self.stop_event = asyncio.Event()
        self.messages = 0
        self.errors = 0
        self.reconnects = 0
        self.dropped = 0
        self.last_message: datetime | None = None
        self.connections: dict[str, bool] = {
            "spot": False,
            "futures": False,
            "futures_market": False,
            "futures_public": False,
        }
        self.subscriptions: dict[str, list[str]] = {
            "spot": [],
            "futures_market": [],
            "futures_public": [],
        }
        self.stream_counters: dict[tuple[str, str, str], dict] = defaultdict(
            lambda: {
                "received": 0,
                "enqueued": 0,
                "processed": 0,
                "queue_dropped": 0,
                "coalesced": 0,
                "backpressure_count": 0,
                "backpressure_ms": 0.0,
                "processing_latency_ms": 0.0,
                "max_processing_latency_ms": 0.0,
                "last_receive_time": None,
                "last_processed_time": None,
                "last_event_time": None,
                "oldest_pending_time": None,
            }
        )
        self._trade_batches: dict[tuple[str, str], dict] = {}
        self._latest: dict[tuple[str, str, str], tuple[dict, str]] = {}
        self._latest_updated: dict[tuple[str, str, str], float] = {}
        self._latest_emitted: dict[tuple[str, str, str], float] = {}
        self.channel_generations: dict[str, int] = defaultdict(int)
        self.connected_generations: dict[str, int] = {}
        self.stream_generations: dict[tuple[str, str], int] = defaultdict(int)
        self.active_sockets: dict[str, object] = {}
        self.reconnect_transitions: list[dict[str, object]] = []

    async def consume(self, priority: str = "trade", shard: int = 0) -> None:
        source_queue = {
            "critical": self.critical_queue,
            "trade": self.trade_queue,
            "depth": self.depth_queues[shard],
            "derivatives": self.derivatives_queue,
            "candle": self.candle_queue,
            "light": self.light_queue,
        }[priority]
        while not self.stop_event.is_set() or not source_queue.empty():
            try:
                payload, market = await asyncio.wait_for(source_queue.get(), timeout=0.1)
            except TimeoutError:
                continue
            try:
                await self.handler(payload, market)
                stream, symbol, _ = self._message_identity(payload)
                counter = self.stream_counters[(market, symbol, stream)]
                weight = int(payload.get("_bmi_trade_count", 1))
                counter["processed"] += weight
                processed_at = datetime.now(UTC)
                counter["last_processed_time"] = processed_at
                received_at = payload.get("_bmi_receive_time")
                if isinstance(received_at, datetime):
                    latency = max(0.0, (processed_at - received_at).total_seconds() * 1000)
                    counter["processing_latency_ms"] = latency
                    counter["max_processing_latency_ms"] = max(
                        counter["max_processing_latency_ms"], latency
                    )
                accounted = counter["processed"] + (
                    counter["coalesced"] if stream in LATEST_STREAMS else 0
                )
                if accounted >= counter["received"]:
                    counter["oldest_pending_time"] = None
            except Exception:
                self.errors += 1
                logger.exception("message_processing_failed", extra={"market": market})
            finally:
                source_queue.task_done()

    async def connect(self, market: str, streams: list[str], channel: str | None = None) -> None:
        if not streams:
            return
        connection_key = channel or market
        unique_streams = list(dict.fromkeys(streams))
        previous_streams = set(self.subscriptions.get(connection_key, []))
        if self.subscriptions.get(connection_key) != unique_streams:
            self.channel_generations[connection_key] += 1
        connection_generation = self.channel_generations[connection_key]
        local_stream_generations: dict[str, int] = {}
        for stream_name in unique_streams:
            stream_key = (market, stream_name)
            if stream_name not in previous_streams:
                self.stream_generations[stream_key] += 1
            local_stream_generations[stream_name] = self.stream_generations[stream_key]
        self.connections.setdefault(connection_key, False)
        self.subscriptions.setdefault(connection_key, [])
        if market == "spot":
            base = "wss://stream.binance.com:9443/stream?streams="
        elif channel and channel.startswith("futures_public"):
            base = "wss://fstream.binance.com/public/stream?streams="
        else:
            base = "wss://fstream.binance.com/market/stream?streams="
        url = base + "/".join(unique_streams)
        self.subscriptions[connection_key] = unique_streams
        attempt = 0
        has_connected = False
        while not self.stop_event.is_set():
            try:
                async with websockets.connect(
                    url,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=10,
                    max_queue=1024,
                    open_timeout=10,
                ) as socket:
                    reconnect_cycle = has_connected
                    if reconnect_cycle:
                        connection_generation, local_stream_generations = (
                            self._advance_reconnect_generation(
                                market, connection_key, unique_streams
                            )
                        )
                        for transition in reversed(self.reconnect_transitions):
                            if (
                                transition["channel"] == connection_key
                                and "generation_after" not in transition
                            ):
                                transition["generation_after"] = connection_generation
                                transition["reconnected_at"] = datetime.now(UTC).isoformat()
                                break
                    has_connected = True
                    self.active_sockets[connection_key] = socket
                    self.connections[connection_key] = True
                    self.connected_generations[connection_key] = connection_generation
                    self._update_futures_connection()
                    attempt = 0
                    async for raw in socket:
                        payload = json.loads(raw)
                        self.messages += 1
                        received_at = datetime.now(UTC)
                        self.last_message = received_at
                        stream, symbol, event_time = self._message_identity(payload)
                        counter_key = (market, symbol, stream)
                        counter = self.stream_counters[counter_key]
                        counter["received"] += 1
                        counter["last_receive_time"] = received_at
                        counter["last_event_time"] = event_time
                        counter["oldest_pending_time"] = (
                            counter["oldest_pending_time"] or received_at
                        )
                        payload["_bmi_receive_time"] = received_at
                        payload["_bmi_channel"] = connection_key
                        payload["_bmi_reconnect"] = reconnect_cycle
                        payload_stream = str(payload.get("stream", "")).lower()
                        payload["_bmi_generation"] = local_stream_generations.get(
                            payload_stream, self.channel_generations[connection_key]
                        )
                        if stream == "aggTrade":
                            if self.individual_trade_handler is not None:
                                await self.individual_trade_handler(payload, market)
                            self._accumulate_trade(payload, market, counter)
                            continue
                        if stream in LATEST_STREAMS:
                            self._store_latest(payload, market, counter_key, counter)
                            continue
                        target_queue = (
                            self.depth_queues[
                                zlib.crc32(symbol.encode("ascii")) % len(self.depth_queues)
                            ]
                            if stream == "depthUpdate"
                            else self.critical_queue
                        )
                        await self._put_lossless(target_queue, payload, market, counter, weight=1)
                    self.active_sockets.pop(connection_key, None)
            except asyncio.CancelledError:
                if self.connected_generations.get(connection_key) == connection_generation:
                    self.connections[connection_key] = False
                self._update_futures_connection()
                raise
            except (
                OSError,
                TimeoutError,
                websockets.WebSocketException,
                json.JSONDecodeError,
            ) as exc:
                if self.connected_generations.get(connection_key) == connection_generation:
                    self.connections[connection_key] = False
                self._update_futures_connection()
                self.errors += 1
                self.reconnects += 1
                delay = min(60, 2 ** min(attempt, 6)) + random.random()
                logger.warning(
                    "websocket_reconnecting",
                    extra={"market": market, "delay": delay, "error": type(exc).__name__},
                )
                self.reconnect_transitions.append(
                    {
                        "channel": connection_key,
                        "market": market,
                        "generation_before": connection_generation,
                        "disconnected_at": datetime.now(UTC).isoformat(),
                        "reason": type(exc).__name__,
                        "symbols": len(
                            {
                                stream.split("@", 1)[0]
                                for stream in unique_streams
                                if "@" in stream
                            }
                        ),
                    }
                )
                attempt += 1
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=delay)
                except TimeoutError:
                    pass
        if self.connected_generations.get(connection_key) == connection_generation:
            self.connections[connection_key] = False
        self.active_sockets.pop(connection_key, None)
        self._update_futures_connection()

    def _advance_reconnect_generation(
        self, market: str, connection_key: str, streams: list[str]
    ) -> tuple[int, dict[str, int]]:
        """Assign a fresh generation to a new physical socket with unchanged membership."""
        self.channel_generations[connection_key] += 1
        generations: dict[str, int] = {}
        for stream_name in streams:
            stream_key = (market, stream_name)
            self.stream_generations[stream_key] += 1
            generations[stream_name] = self.stream_generations[stream_key]
        return self.channel_generations[connection_key], generations

    async def _put_lossless(
        self,
        queue: asyncio.Queue,
        payload: dict,
        market: str,
        counter: dict,
        *,
        weight: int,
    ) -> None:
        started = time.monotonic()
        if queue.full():
            counter["backpressure_count"] += 1
        await queue.put((payload, market))
        waited_ms = (time.monotonic() - started) * 1000
        if waited_ms >= 1:
            counter["backpressure_ms"] += waited_ms
        counter["enqueued"] += weight

    def _accumulate_trade(self, payload: dict, market: str, counter: dict) -> None:
        data = payload.get("data", payload)
        symbol = str(data["s"]).upper()
        key = (market, symbol)
        price = float(data["p"])
        quantity = float(data["q"])
        quote = price * quantity
        batch = self._trade_batches.setdefault(
            key,
            {
                "started": time.monotonic(),
                "first_time": data.get("T") or data.get("E"),
                "last_time": data.get("T") or data.get("E"),
                "buy_quote": 0.0,
                "sell_quote": 0.0,
                "buy_quantity": 0.0,
                "sell_quantity": 0.0,
                "buy_count": 0,
                "sell_count": 0,
                "buy_max_quote": 0.0,
                "sell_max_quote": 0.0,
                "latest": data,
                "receive_time": payload["_bmi_receive_time"],
            },
        )
        side = "sell" if data["m"] else "buy"
        batch[f"{side}_quote"] += quote
        batch[f"{side}_quantity"] += quantity
        batch[f"{side}_count"] += 1
        batch[f"{side}_max_quote"] = max(batch[f"{side}_max_quote"], quote)
        batch["last_time"] = data.get("T") or data.get("E")
        batch["latest"] = data
        counter["coalesced"] += 1

    async def flush_trade_batches(self, interval: float = 1.0) -> None:
        while True:
            await asyncio.sleep(interval)
            now = time.monotonic()
            due = [
                (key, batch)
                for key, batch in self._trade_batches.items()
                if self.stop_event.is_set() or now - batch["started"] >= interval
            ]
            for key, batch in due:
                if self._trade_batches.get(key) is not batch:
                    continue
                self._trade_batches.pop(key, None)
                market, symbol = key
                counter = self.stream_counters[(market, symbol, "aggTrade")]
                latest = batch["latest"]
                for side in ("buy", "sell"):
                    count = batch[f"{side}_count"]
                    if not count:
                        continue
                    quote = batch[f"{side}_quote"]
                    quantity = batch[f"{side}_quantity"]
                    price = quote / quantity if quantity else float(latest["p"])
                    payload = {
                        "e": "aggTrade",
                        "E": batch["last_time"],
                        "T": batch["last_time"],
                        "s": symbol,
                        "a": latest.get("a", 0),
                        "p": str(price),
                        "q": str(quantity),
                        "m": side == "sell",
                        "_bmi_trade_count": count,
                        "_bmi_max_quote": batch[f"{side}_max_quote"],
                        "_bmi_first_time": batch["first_time"],
                        "_bmi_last_time": batch["last_time"],
                        "_bmi_receive_time": batch["receive_time"],
                    }
                    await self._put_lossless(
                        self.trade_queue,
                        payload,
                        market,
                        counter,
                        weight=count,
                    )
            if self.stop_event.is_set() and not self._trade_batches:
                return

    def _store_latest(
        self, payload: dict, market: str, key: tuple[str, str, str], counter: dict
    ) -> None:
        if key in self._latest:
            counter["coalesced"] += 1
        self._latest[key] = (payload, market)
        self._latest_updated[key] = time.monotonic()

    async def flush_latest(self) -> None:
        intervals = {"bookTicker": 0.2, "markPriceUpdate": 1.0, "kline": 1.0}
        queues = {
            "bookTicker": self.light_queue,
            "markPriceUpdate": self.derivatives_queue,
            "kline": self.candle_queue,
        }
        while True:
            await asyncio.sleep(0.05)
            now = time.monotonic()
            for key, item in list(self._latest.items()):
                interval = intervals[key[2]]
                if now - self._latest_emitted.get(key, 0) < interval:
                    continue
                current = self._latest.pop(key, None)
                if current is None:
                    continue
                self._latest_updated.pop(key, None)
                self._latest_emitted[key] = now
                payload, market = current
                counter = self.stream_counters[key]
                await self._put_lossless(queues[key[2]], payload, market, counter, weight=1)
            if self.stop_event.is_set() and not self._latest:
                return

    def _update_futures_connection(self) -> None:
        spot_channels = [
            value
            for key, value in self.connections.items()
            if key.startswith("spot_deep") and self.subscriptions.get(key)
        ]
        self.connections["spot"] = bool(spot_channels) and all(spot_channels)
        market_channels = [
            value
            for key, value in self.connections.items()
            if key.startswith("futures_market") and self.subscriptions.get(key)
        ]
        public_channels = [
            value
            for key, value in self.connections.items()
            if key.startswith("futures_public") and self.subscriptions.get(key)
        ]
        self.connections["futures"] = (
            bool(market_channels)
            and all(market_channels)
            and (not public_channels or all(public_channels))
        )

    @staticmethod
    def _message_identity(payload: dict) -> tuple[str, str, datetime | None]:
        data = payload.get("data", payload)
        stream_name = str(payload.get("stream", ""))
        event = str(data.get("e", ""))
        if event:
            stream = event
        elif "@bookTicker" in stream_name:
            stream = "bookTicker"
        else:
            stream = stream_name.rsplit("@", 1)[-1] if stream_name else "unknown"
        order = data.get("o", {}) if event == "forceOrder" else {}
        symbol = str(data.get("s") or order.get("s") or "").upper() or "UNKNOWN"
        timestamp = data.get("E") or data.get("T")
        event_time = datetime.fromtimestamp(float(timestamp) / 1000, tz=UTC) if timestamp else None
        return stream, symbol, event_time

    def diagnostics(self) -> dict:
        now = datetime.now(UTC)
        depth_size = sum(queue.qsize() for queue in self.depth_queues)
        streams = []
        totals: dict[tuple[str, str], dict] = defaultdict(
            lambda: {
                "received": 0,
                "enqueued": 0,
                "processed": 0,
                "dropped": 0,
                "coalesced": 0,
                "backpressure_count": 0,
                "oldest_age": 0.0,
                "latency": 0.0,
            }
        )
        for (market, symbol, stream), values in sorted(self.stream_counters.items()):
            oldest_age = (
                max(0.0, (now - values["oldest_pending_time"]).total_seconds())
                if values["oldest_pending_time"]
                else 0.0
            )
            row = {
                "market_type": market,
                "symbol": symbol,
                "stream": stream,
                "oldest_age": oldest_age,
                "latency": values["processing_latency_ms"],
                **{
                    key: value.isoformat() if isinstance(value, datetime) else value
                    for key, value in values.items()
                },
            }
            streams.append(row)
            total = totals[(market, stream)]
            total["received"] += values["received"]
            total["enqueued"] += values["enqueued"]
            total["processed"] += values["processed"]
            total["dropped"] += values["queue_dropped"]
            total["coalesced"] += values["coalesced"]
            total["backpressure_count"] += values["backpressure_count"]
            total["oldest_age"] = max(total["oldest_age"], oldest_age)
            total["latency"] = max(total["latency"], values["processing_latency_ms"])
            if values["last_processed_time"]:
                total["last_processed_time"] = max(
                    total.get("last_processed_time", values["last_processed_time"]),
                    values["last_processed_time"],
                )
        queue_rows = {
            "critical": self.critical_queue,
            "trade": self.trade_queue,
            "derivatives": self.derivatives_queue,
            "candle": self.candle_queue,
            "light": self.light_queue,
        }
        return {
            "connections": self.connections.copy(),
            "subscriptions": self.subscriptions.copy(),
            "connection_generations": dict(self.channel_generations),
            "connected_generations": dict(self.connected_generations),
            "channel_generations": dict(self.channel_generations),
            "reconnect_transitions": self.reconnect_transitions[-20:],
            "stream_generation_count": len(self.stream_generations),
            "queue": {
                "size": sum(queue.qsize() for queue in queue_rows.values()) + depth_size,
                "queues": {
                    name: {
                        "size": queue.qsize(),
                        "capacity": queue.maxsize,
                        "utilization": queue.qsize() / queue.maxsize,
                    }
                    for name, queue in queue_rows.items()
                },
                "depth_size": depth_size,
                "depth_shards": [queue.qsize() for queue in self.depth_queues],
                "depth_capacity": sum(queue.maxsize for queue in self.depth_queues),
                "pending_trade_batches": len(self._trade_batches),
                "pending_latest": len(self._latest),
                "queue_dropped_total": self.dropped,
            },
            "stream_totals": [
                {
                    "market_type": market,
                    "stream": stream,
                    **{
                        key: value.isoformat() if isinstance(value, datetime) else value
                        for key, value in values.items()
                    },
                }
                for (market, stream), values in sorted(totals.items())
            ],
            "reconnects": self.reconnects,
            "errors": self.errors,
            "last_message": self.last_message.isoformat() if self.last_message else None,
            "streams": streams,
        }

    async def shutdown(self, drain_timeout: float = 5.0) -> None:
        self.stop_event.set()
        # Let the periodic coalescers publish their final lossless/latest snapshots.
        await asyncio.sleep(0.15)
        queues = [
            self.critical_queue,
            self.trade_queue,
            *self.depth_queues,
            self.derivatives_queue,
            self.candle_queue,
            self.light_queue,
        ]
        try:
            await asyncio.wait_for(
                asyncio.gather(*(queue.join() for queue in queues)),
                timeout=drain_timeout,
            )
        except TimeoutError:
            logger.warning(
                "queue_drain_timeout",
                extra={"remaining_messages": sum(queue.qsize() for queue in queues)},
            )
