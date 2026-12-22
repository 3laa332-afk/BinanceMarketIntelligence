from __future__ import annotations

import asyncio
import logging
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

import httpx

from app.orderbooks.book import (
    LocalOrderBook,
    OrderBookDelta,
    SequenceGap,
    StartupAlignment,
)

logger = logging.getLogger(__name__)

REASON_NAMES = (
    "startup_alignment",
    "spot_first_event_mismatch",
    "spot_true_sequence_gap",
    "futures_pu_mismatch",
    "futures_true_sequence_gap",
    "stale_generation_rejected",
    "membership_change",
    "ranking_refresh_unchanged",
    "websocket_reconnect",
    "snapshot_http_429",
    "snapshot_timeout",
    "snapshot_other_error",
    "buffer_overflow",
    "buffer_event_expired",
    "out_of_order_event",
    "resync_requested",
    "resync_deduplicated",
    "resync_started",
    "resync_completed",
    "resync_failed",
    "resync_backoff",
    "synchronized_lost",
    "synchronized_restored",
)


class OrderBookManager:
    def __init__(self, rest, max_levels: int = 1000, stale_seconds: int = 10) -> None:
        self.rest = rest
        self.max_levels = max_levels
        self.stale_seconds = stale_seconds
        self.books: dict[tuple[str, str], LocalOrderBook] = {}
        self.required: set[tuple[str, str]] | None = None
        self.locks: dict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)
        self.sync_tasks: dict[tuple[str, str], asyncio.Task] = {}
        self.sync_tokens: dict[tuple[str, str], int] = defaultdict(int)
        self.sync_failures: dict[tuple[str, str], int] = defaultdict(int)
        self.snapshot_semaphore = asyncio.Semaphore(4)
        self.ignored_old_generation = 0
        self._first_gap_logged: set[tuple[str, str]] = set()
        self.last_depth_message: datetime | None = None
        self.processed = 0
        self.processing_latency_ms = 0.0
        self.reason_counters: Counter[tuple[str, str, str]] = Counter()

    def _count(self, key: tuple[str, str], reason: str, amount: int = 1) -> None:
        self.reason_counters[(key[0], key[1], reason)] += amount

    async def on_message(self, payload: dict[str, Any], market_type: str) -> None:
        started = datetime.now(UTC)
        data = payload.get("data", payload)
        symbol = str(data["s"]).upper()
        key = (market_type, symbol)
        if self.required is not None and key not in self.required:
            return
        async with self.locks[key]:
            await self._process_message(payload, market_type, key, started)

    async def _process_message(
        self,
        payload: dict[str, Any],
        market_type: str,
        key: tuple[str, str],
        started: datetime,
    ) -> None:
        data = payload.get("data", payload)
        symbol = key[1]
        book = self.books.setdefault(key, LocalOrderBook(market_type, symbol, self.max_levels))
        generation = int(payload.get("_bmi_generation", 0))
        group = payload.get("_bmi_channel")
        if generation < book.connection_generation:
            self.ignored_old_generation += 1
            self._count(key, "stale_generation_rejected")
            return
        if generation > book.connection_generation:
            old_task = self.sync_tasks.pop(key, None)
            if old_task:
                old_task.cancel()
            self.sync_tokens[key] += 1
            self._count(
                key,
                "websocket_reconnect"
                if payload.get("_bmi_reconnect")
                else "membership_change",
            )
            if book.status == "synchronized":
                self._count(key, "synchronized_lost")
            book.reset_for_generation(generation, str(group) if group else None)
        receive_time = payload.get("_bmi_receive_time", started)
        delta = OrderBookDelta(
            market_type=market_type,
            symbol=symbol,
            first_update_id=int(data["U"]),
            final_update_id=int(data["u"]),
            previous_update_id=int(data["pu"]) if data.get("pu") is not None else None,
            bids=[(str(p), str(q)) for p, q in data["b"]],
            asks=[(str(p), str(q)) for p, q in data["a"]],
            event_time=datetime.fromtimestamp(data.get("E", 0) / 1000, tz=UTC),
            receive_time=receive_time,
        )
        self.last_depth_message = receive_time
        if book.status in {"initializing", "resyncing", "unavailable"}:
            book.buffer_delta(delta)
            self._ensure_sync(key)
        elif book.status == "buffering":
            book.buffer_delta(delta)
            if book.snapshot_last_update_id is None:
                self._ensure_sync(key)
            else:
                try:
                    book._align_buffer()
                except StartupAlignment as exc:
                    self._count(key, "startup_alignment")
                    self.sync_failures[key] += 1
                    self._log_failure(key, book, delta, str(exc), "startup_alignment")
                    self._ensure_sync(key)
        else:
            try:
                book.apply(delta)
            except SequenceGap as exc:
                book.buffer.append(delta)
                book.resync_count += 1
                self._count(
                    key,
                    "futures_pu_mismatch"
                    if market_type == "futures"
                    else "spot_true_sequence_gap",
                )
                self._count(key, f"{market_type}_true_sequence_gap")
                self.sync_failures[key] += 1
                self._log_failure(key, book, delta, str(exc), "true_sequence_gap")
                self._ensure_sync(key)
        self.processed += 1
        self.processing_latency_ms = (datetime.now(UTC) - started).total_seconds() * 1000

    def _ensure_sync(self, key: tuple[str, str]) -> None:
        self._count(key, "resync_requested")
        task = self.sync_tasks.get(key)
        if task is None or task.done():
            self.sync_tokens[key] += 1
            token = self.sync_tokens[key]
            self._count(key, "resync_started")
            self.sync_tasks[key] = asyncio.create_task(self._synchronize(key, token))
        else:
            self._count(key, "resync_deduplicated")

    async def _synchronize(self, key: tuple[str, str], token: int) -> None:
        while key in self.books and key in (self.required or {key}):
            failures = self.sync_failures[key]
            if failures:
                self._count(key, "resync_backoff")
                await asyncio.sleep(min(30.0, 0.5 * (2 ** min(failures - 1, 6))))
            if token != self.sync_tokens[key]:
                return
            book = self.books[key]
            try:
                async with self.snapshot_semaphore:
                    snapshot = await self.rest.depth(book.symbol, book.market_type, self.max_levels)
                if token != self.sync_tokens[key]:
                    return
                async with self.locks[key]:
                    if token != self.sync_tokens[key]:
                        return
                    book.load_snapshot(
                        int(snapshot["lastUpdateId"]),
                        snapshot.get("bids", []),
                        snapshot.get("asks", []),
                    )
                    self.sync_failures[key] = 0
                    self._count(key, "resync_completed")
                    self._count(key, "synchronized_restored")
                    return
            except StartupAlignment as exc:
                async with self.locks[key]:
                    self._count(key, "startup_alignment")
                    self.sync_failures[key] += 1
                    first = book.buffer[0] if book.buffer else None
                    self._log_failure(key, book, first, str(exc), "startup_alignment")
            except SequenceGap as exc:
                async with self.locks[key]:
                    book.resync_count += 1
                    self._count(key, f"{key[0]}_true_sequence_gap")
                    self.sync_failures[key] += 1
                    first = book.buffer[0] if book.buffer else None
                    self._log_failure(key, book, first, str(exc), "true_sequence_gap")
            except (OSError, TimeoutError, httpx.HTTPError, KeyError, ValueError) as exc:
                async with self.locks[key]:
                    book.status = "unavailable"
                    self.sync_failures[key] += 1
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                        reason = "snapshot_http_429"
                    elif isinstance(exc, TimeoutError):
                        reason = "snapshot_timeout"
                    else:
                        reason = "snapshot_other_error"
                    self._count(key, reason)
                    self._count(key, "resync_failed")
                    self._log_failure(key, book, None, type(exc).__name__, "snapshot_error")

    def _log_failure(
        self,
        key: tuple[str, str],
        book: LocalOrderBook,
        current: OrderBookDelta | None,
        reason: str,
        category: str,
    ) -> None:
        first = book.buffer[0] if book.buffer else None
        if category == "true_sequence_gap" and key in self._first_gap_logged:
            return
        if category == "true_sequence_gap":
            self._first_gap_logged.add(key)
        logger.warning(
            "orderbook_sync_failure",
            extra={
                "market_type": key[0],
                "symbol": key[1],
                "snapshot_last_update_id": book.snapshot_last_update_id,
                "first_buffered_U": first.first_update_id if first else None,
                "first_buffered_u": first.final_update_id if first else None,
                "previous_u": book.last_update_id,
                "current_U": current.first_update_id if current else None,
                "current_u": current.final_update_id if current else None,
                "current_pu": current.previous_update_id if current else None,
                "buffer_size": len(book.buffer),
                "gap_reason": reason,
                "gap_category": category,
                "websocket_group": book.websocket_group,
                "last_message_time": (
                    book.last_update_at.isoformat() if book.last_update_at else None
                ),
            },
        )

    def reconcile(self, required: set[tuple[str, str]]) -> None:
        unchanged = self.required == set(required)
        self.required = set(required)
        if unchanged:
            for key in required:
                self._count(key, "ranking_refresh_unchanged")
        for key in required:
            self.books.setdefault(key, LocalOrderBook(*key, self.max_levels))
        for key in set(self.books) - required:
            task = self.sync_tasks.pop(key, None)
            if task:
                task.cancel()
            self.sync_tokens[key] += 1
            del self.books[key]
            self.locks.pop(key, None)

    def get(self, market_type: str, symbol: str) -> LocalOrderBook | None:
        return self.books.get((market_type, symbol.upper()))

    def diagnostics(self) -> dict:
        states = [book.state() for book in self.books.values()]
        for state in states:
            if (
                state["status"] == "synchronized"
                and state["age_seconds"] is not None
                and state["age_seconds"] > self.stale_seconds
            ):
                state["status"] = "stale"
        reason_totals: Counter[str] = Counter({reason: 0 for reason in REASON_NAMES})
        reason_by_book: list[dict[str, Any]] = []
        for (market, symbol, reason), count in sorted(self.reason_counters.items()):
            reason_totals[reason] += count
            reason_by_book.append(
                {
                    "market_type": market,
                    "symbol": symbol,
                    "reason": reason,
                    "count": count,
                }
            )
        return {
            "requested": len(states),
            "synchronized": sum(s["status"] == "synchronized" for s in states),
            "stale": sum(s["status"] == "stale" for s in states),
            "resyncing": sum(s["status"] == "resyncing" for s in states),
            "sequence_gaps": sum(s["sequence_gaps"] for s in states),
            "true_sequence_gaps": sum(s["true_sequence_gaps"] for s in states),
            "startup_alignments": sum(s["startup_alignments"] for s in states),
            "resync_count": sum(s["resync_count"] for s in states),
            "ignored_old_generation": self.ignored_old_generation,
            "last_depth_message": (
                self.last_depth_message.isoformat() if self.last_depth_message else None
            ),
            "processed": self.processed,
            "processing_latency_ms": self.processing_latency_ms,
            "reason_counters": dict(reason_totals),
            "reason_counters_by_book": reason_by_book,
            "books": states,
        }
