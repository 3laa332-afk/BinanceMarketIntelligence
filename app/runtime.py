from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.alerts.alert_manager import AlertManager
from app.alerts.dominance_monitor import DominanceMonitor
from app.alerts.telegram_notifier import TelegramNotifier
from app.auto_scheduler import AutoScheduler
from app.chart_engine import ChartIntelligenceService
from app.collectors.futures_collector import (
    futures_depth_streams,
    futures_market_streams,
)
from app.collectors.rest_client import PublicRestClient
from app.collectors.spot_collector import spot_deep_streams, spot_depth_streams
from app.collectors.websocket_manager import WebSocketManager
from app.config import Settings
from app.content_engine import ContentEngineConfig, ContentEventService
from app.content_engine.writer import ContentWriterConfig, ContentWriterService
from app.content_intelligence import ContentIntelligenceService
from app.engines.anomaly_engine import RobustAnomalyEngine
from app.engines.derivatives_engine import DerivativesEngine, classify_price_oi
from app.engines.derivatives_state_engine import describe_derivatives
from app.engines.evidence_fusion_engine import EvidenceFusionEngine
from app.engines.large_trade_engine import LargeTradeEngine
from app.engines.liquidation_engine import LiquidationEngine
from app.engines.liquidity_engine import LiquidityEngine
from app.engines.market_intelligence_engine import compose_signal
from app.engines.orderbook_engine import best_bid_ask_metrics
from app.engines.regime_engine import detect_regime
from app.engines.spot_futures_engine import SpotFuturesEngine
from app.engines.trade_flow_engine import TradeFlowEngine
from app.image_studio import ImageStudioService
from app.model_manager import ModelManager
from app.models.market import (
    BestBidAsk,
    LiquidationEvent,
    MarketEvent,
    MarkPrice,
    NormalizedTrade,
    OpenInterestSnapshot,
)
from app.news_intelligence import NewsIntelligenceService
from app.normalization.binance import normalize_message
from app.operations import OperationsService
from app.orderbooks import OrderBookManager
from app.orderbooks.book import LocalOrderBook
from app.research_writer import AIResearchWriter
from app.square_publisher import SquarePublisherService
from app.x_publisher import x_publisher_service
from app.storage.database import Database
from app.telegram_review import TelegramReviewConfig, TelegramReviewService
from app.universe import DynamicSymbolSelector, MarketUniverseManager

logger = logging.getLogger(__name__)

STORAGE_BATCH_SIZE = 50
MARKET_REFRESH_YIELD_EVERY = 100
ORDERBOOK_ANALYSIS_INTERVAL_SECONDS = 1.0


class MarketRuntime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.database = Database(settings.database_url)
        self.telemetry_database = Database(settings.telemetry_database_url)
        self.rest = PublicRestClient()
        self.chart_intelligence = ChartIntelligenceService(
            self.rest, minimum_draft_confidence=settings.square_chart_draft_min_confidence
        )
        self.image_model_manager = ModelManager()
        self.image_studio = ImageStudioService(model_manager=self.image_model_manager)
        self.news_intelligence = NewsIntelligenceService(rest_client=self.rest, database=self.database)
        self.news_intelligence.runtime = self
        self.research_writer = AIResearchWriter(self)
        self.content_intelligence = ContentIntelligenceService(self)
        self.ws = WebSocketManager(self.handle_message, settings.queue_size)
        self.trade_flow = TradeFlowEngine()
        self.anomaly = RobustAnomalyEngine()
        self.liquidations = LiquidationEngine()
        self.large_trades = LargeTradeEngine()
        self.derivatives = DerivativesEngine()
        self.liquidity = LiquidityEngine()
        self.spot_futures = SpotFuturesEngine()
        self.evidence_fusion = EvidenceFusionEngine(self)
        self.cross_market_queue: asyncio.Queue[str] = asyncio.Queue(
            maxsize=self.spot_futures.queue_capacity
        )
        self._cross_market_pending: set[str] = set()
        self._last_cross_market_enqueue: dict[str, float] = {}
        self._last_cross_market_persist: dict[str, float] = {}
        self._last_cross_market_state: dict[str, str] = {}
        self.cross_market_storage_errors = 0
        self.orderbooks = OrderBookManager(self.rest)
        self.notifier = TelegramNotifier(
            settings.telegram_bot_token, settings.telegram_chat_id, settings.telegram_enabled
        )
        self.alerts = AlertManager(
            self.telemetry_database, TelegramNotifier('', '', False), settings.alert_min_confidence
        )
        self.latest: dict[tuple[str, str], dict[str, Any]] = {}
        self.started_at = datetime.now(UTC)
        self.tasks: list[asyncio.Task] = []
        self.event_loop_lag_ms = 0.0
        self.event_loop_lag_max_ms = 0.0
        self._event_loop_lag_task: asyncio.Task | None = None
        self.running = False
        self._last_trade_flow_persist: dict[tuple[str, str], float] = {}
        self._last_market_snapshot_persist: dict[tuple[str, str, str], float] = {}
        self._last_orderbook_persist: dict[tuple[str, str], float] = {}
        self._last_orderbook_analysis: dict[tuple[str, str], float] = {}
        self.liquidity_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=500)
        self._liquidity_latest: dict[tuple[str, str], LocalOrderBook] = {}
        self._liquidity_pending: set[tuple[str, str]] = set()
        self.liquidity_drops = 0
        self.liquidity_storage_errors = 0
        self._last_event_emit: dict[tuple[str, str, str], float] = {}
        self.storage_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=20_000)
        self.large_trade_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=2000)
        self.large_trade_backpressure_count = 0
        self.large_trade_storage_errors = 0
        self.ws.individual_trade_handler = self.handle_individual_trade
        self.storage_backpressure_count = 0
        self.storage_shed_count = 0
        self.storage_max_queue_size = 0
        self.universe = MarketUniverseManager(self.rest, settings.quote_assets)
        self.selector = DynamicSymbolSelector(
            settings.pinned_watchlist,
            settings.min_quote_volume_usdt,
            settings.min_tier_residence_seconds,
        )
        self.rankings: dict[str, list[dict[str, Any]]] = {"spot": [], "futures": []}
        self.deep_symbols: dict[str, set[str]] = {"spot": set(), "futures": set()}
        self.advanced_symbols: dict[str, set[str]] = {"spot": set(), "futures": set()}
        self.deep_tasks: dict[str, tuple[tuple[str, ...], asyncio.Task]] = {}
        self.light_updates = 0
        self.initialization_state = "not_started"
        self.next_retry_at: datetime | None = None
        self.content_events = ContentEventService(
            self,
            ContentEngineConfig(
                enabled=settings.content_engine_enabled,
                scan_interval_seconds=settings.content_engine_scan_interval_seconds,
                maximum_market_data_age_seconds=settings.content_engine_maximum_market_data_age_seconds,
                maximum_derivatives_age_seconds=settings.content_engine_maximum_derivatives_age_seconds,
                maximum_orderbook_age_seconds=settings.content_engine_maximum_orderbook_age_seconds,
                maximum_cross_market_age_seconds=settings.content_engine_maximum_cross_market_age_seconds,
                event_expiry_seconds=settings.content_engine_event_expiry_seconds,
            ),
        )
        self.content_writer = ContentWriterService(
            self,
            ContentWriterConfig(
                enabled=settings.content_writer_enabled,
                provider=settings.content_writer_provider
                if settings.content_writer_llm_api_key
                else "deterministic",
                default_length=settings.content_writer_default_length,
                scan_interval_seconds=max(float(settings.content_writer_scan_interval_seconds), 600.0),
                maximum_event_age_seconds=settings.content_writer_maximum_event_age_seconds,
                # Generate multiple candidates for selection; the publisher
                # enforces the configured global cooldown before every post.
                maximum_drafts_per_scan=1,
                excluded_stablecoins=frozenset(
                    settings.square_excluded_stablecoins
                ),
            ),
        )
        self.dominance_monitor = DominanceMonitor(self, settings)
        self.x_publisher = x_publisher_service(self)
        review_token, review_users, review_chats = self._review_credentials(settings)
        self.telegram_review = TelegramReviewService(
            self,
            TelegramReviewConfig(
                enabled=settings.telegram_review_enabled,
                token=review_token,
                allowed_user_ids=frozenset(review_users),
                allowed_chat_ids=frozenset(review_chats),
            ),
        )
        self.square_publisher = SquarePublisherService(
            self,
            settings.square_publisher_enabled,
            settings.square_credential_file,
            settings.square_maximum_draft_age_seconds,
            global_cooldown_minutes=settings.square_global_cooldown_minutes,
            symbol_cooldown_minutes=min(settings.square_symbol_cooldown_minutes, 15),
            daily_post_limit=max(settings.square_daily_post_limit, 200),
            excluded_stablecoins=settings.square_excluded_stablecoins,
            image_posts_enabled=settings.square_image_posts_enabled,
        )
        self.operations = OperationsService(self)
        self.auto_scheduler = AutoScheduler(self, interval_hours=4)

    @staticmethod
    def _review_credentials(settings):
        values = {
            "TELEGRAM_BOT_TOKEN": settings.telegram_bot_token,
            "TELEGRAM_ALLOWED_USER_IDS": settings.telegram_allowed_user_ids,
            "TELEGRAM_ALLOWED_CHAT_IDS": settings.telegram_allowed_chat_ids,
        }
        if settings.telegram_review_credential_file:
            try:
                for line in (
                    Path(settings.telegram_review_credential_file)
                    .read_text(encoding="utf-8-sig")
                    .splitlines()
                ):
                    if "=" not in line or line.lstrip().startswith("#"):
                        continue
                    key, value = line.split("=", 1)
                    if key.strip() in values and value.strip():
                        values[key.strip()] = value.strip()
            except OSError:
                pass

        def ids(value):
            if isinstance(value, list):
                return value
            try:
                return [int(item) for item in json.loads(value)]
            except (ValueError, TypeError, json.JSONDecodeError):
                return [int(item.strip()) for item in str(value).split(",") if item.strip()]

        return (
            str(values["TELEGRAM_BOT_TOKEN"]),
            ids(values["TELEGRAM_ALLOWED_USER_IDS"]),
            ids(values["TELEGRAM_ALLOWED_CHAT_IDS"]),
        )

    async def start(self) -> None:
        self._event_loop_lag_task = asyncio.create_task(
            self._monitor_event_loop_lag(), name="event-loop-lag-monitor"
        )
        await self.database.initialize()
        await self.telemetry_database.initialize()
        await self.operations.initialize()
        self.running = True
        self.tasks = (
            [
                asyncio.create_task(
                    self.ws.consume("critical"), name=f"ws-critical-consumer-{index}"
                )
                for index in range(2)
            ]
            + [
                asyncio.create_task(self.ws.consume("trade"), name=f"ws-trade-consumer-{index}")
                for index in range(4)
            ]
            + [
                asyncio.create_task(
                    self.ws.consume("depth", index), name=f"ws-depth-consumer-{index}"
                )
                for index in range(4)
            ]
            + [
                asyncio.create_task(
                    self.ws.consume("derivatives"), name=f"ws-derivatives-consumer-{index}"
                )
                for index in range(2)
            ]
            + [
                asyncio.create_task(self.ws.consume("candle"), name="ws-candle-consumer"),
                asyncio.create_task(self.ws.consume("light"), name="ws-light-consumer"),
                asyncio.create_task(self.ws.flush_trade_batches(), name="ws-trade-batcher"),
                asyncio.create_task(self.ws.flush_latest(), name="ws-latest-coalescer"),
                asyncio.create_task(self.storage_loop(), name="storage-batch-writer"),
                asyncio.create_task(self.large_trade_loop(), name="large-trade-event-consumer"),
                asyncio.create_task(self.cross_market_loop(), name="cross-market-consumer"),
            ]
        )
        self.tasks.append(asyncio.create_task(self.liquidity_loop(), name="liquidity-consumer"))
        self.initialization_state = "discovering_universe"
        # Do not hold ASGI lifespan startup open on Binance DNS, exchangeInfo,
        # ticker, and bookTicker requests. The dynamic loop performs initial
        # discovery and retries in the background while /health remains reachable.
        self.tasks.append(asyncio.create_task(self.dynamic_loop(), name="dynamic-universe"))
        if self.settings.enable_futures:
            self.tasks.append(asyncio.create_task(self.poll_derivatives(), name="rest-poller"))
        self.tasks.append(asyncio.create_task(self.retention_loop(), name="retention"))
        self.tasks.append(asyncio.create_task(self.news_intelligence.run(), name="news-intelligence"))
        self.tasks.append(
            asyncio.create_task(self.dominance_monitor.run(), name="dominance-monitor")
        )
        if self.content_events.config.enabled:
            self.tasks.append(
                asyncio.create_task(self.content_events.run(), name="content-event-scanner")
            )
        self.tasks.append(
            asyncio.create_task(self.content_writer.run(), name="content-writer-scanner")
        )
        self.tasks.append(
            asyncio.create_task(self.telegram_review.run(), name="telegram-review-poller")
        )
        self.tasks.append(
            asyncio.create_task(self.square_publisher.run(), name="square-publisher")
        )
        self.tasks.append(asyncio.create_task(self.x_publisher.run(), name="x-publisher"))
        self.tasks.append(
            asyncio.create_task(self.auto_scheduler.run(), name="auto-scheduler")
        )
        self.tasks.append(
            asyncio.create_task(self.operations.run(), name="operations-control")
        )

    async def stop(self) -> None:
        self.running = False
        self.auto_scheduler.stop()
        if self._event_loop_lag_task:
            self._event_loop_lag_task.cancel()
            await asyncio.gather(self._event_loop_lag_task, return_exceptions=True)
            self._event_loop_lag_task = None
        await self.ws.shutdown()
        try:
            await asyncio.wait_for(self.large_trade_queue.join(), timeout=5)
            await asyncio.wait_for(self.storage_queue.join(), timeout=5)
            await asyncio.wait_for(self.cross_market_queue.join(), timeout=5)
        except TimeoutError:
            logger.warning(
                "phase23_queue_drain_timeout",
                extra={
                    "large_trade_pending": self.large_trade_queue.qsize(),
                    "storage_pending": self.storage_queue.qsize(),
                },
            )
        for task in self.tasks:
            task.cancel()
        for _, task in self.deep_tasks.values():
            task.cancel()
        depth_tasks = [task for _, task in self.deep_tasks.values()]
        await asyncio.gather(*self.tasks, *depth_tasks, return_exceptions=True)
        await self.rest.close()
        await self.news_intelligence.close()
        await self.dominance_monitor.close()
        await self.database.close()
        await self.telemetry_database.close()
        self.image_model_manager.close()

    async def _monitor_event_loop_lag(self, interval_seconds: float = 0.1) -> None:
        loop = asyncio.get_running_loop()
        expected = loop.time() + interval_seconds
        while True:
            await asyncio.sleep(interval_seconds)
            now = loop.time()
            lag_ms = max(0.0, (now - expected) * 1000)
            self.event_loop_lag_ms = round(lag_ms, 2)
            self.event_loop_lag_max_ms = max(self.event_loop_lag_max_ms, self.event_loop_lag_ms)
            expected = now + interval_seconds

    async def handle_message(self, payload: dict, market_type: str) -> None:
        data = payload.get("data", payload)
        if data.get("e") == "depthUpdate":
            await self.orderbooks.on_message(payload, market_type)
            book = self.orderbooks.get(market_type, str(data.get("s", "")))
            if book and book.status == "synchronized":
                key = (market_type, book.symbol)
                now_monotonic = time.monotonic()
                if (
                    now_monotonic - self._last_orderbook_analysis.get(key, 0)
                    < ORDERBOOK_ANALYSIS_INTERVAL_SECONDS
                ):
                    return
                self._last_orderbook_analysis[key] = now_monotonic
                book_metrics = book.metrics()
                if book_metrics and data.get("E"):
                    receive_time = payload.get("_bmi_receive_time", datetime.now(UTC))
                    event_time = datetime.fromtimestamp(float(data["E"]) / 1000, tz=UTC)
                    self.spot_futures.ingest(
                        market_type,
                        book.symbol,
                        book_metrics.mid_price,
                        event_time,
                        receive_time,
                        "orderbook_mid",
                    )
                    self._queue_cross_market(book.symbol)
                snapshot = LocalOrderBook(book.market_type, book.symbol, book.max_levels)
                snapshot.bids, snapshot.asks = dict(book.bids), dict(book.asks)
                snapshot.status = book.status
                snapshot.last_update_id = book.last_update_id
                snapshot.last_update_at = book.last_update_at
                snapshot.connection_generation = book.connection_generation
                self._liquidity_latest[key] = snapshot
                if key not in self._liquidity_pending:
                    try:
                        self.liquidity_queue.put_nowait(key)
                        self._liquidity_pending.add(key)
                    except asyncio.QueueFull:
                        self.liquidity_drops += 1
                        self.liquidity.dropped += 1
            elif book:
                self.liquidity.invalidate(market_type, book.symbol, book.status)
            return
        event = normalize_message(payload, market_type)
        if event is None:
            return
        key = (event.market_type, event.symbol)
        state = self.latest.setdefault(key, {})
        state["last_update"] = event.receive_time
        state["event_time"] = event.event_time
        state["latency_ms"] = max(0, (event.receive_time - event.event_time).total_seconds() * 1000)
        state["source"] = event.source
        if isinstance(event, NormalizedTrade):
            self.liquidity.observe_trade(
                event.market_type,
                event.symbol,
                event.price,
                event.quantity,
                event.event_time,
            )
            self.spot_futures.ingest(
                event.market_type,
                event.symbol,
                event.price,
                event.event_time,
                event.receive_time,
                "aggTrade",
            )
            self._queue_cross_market(event.symbol)
            metrics, metrics_updated = self.trade_flow.ingest_realtime(event)
            state.update(
                {
                    "price": event.price,
                    "buy_volume": metrics.buy_volume,
                    "sell_volume": metrics.sell_volume,
                    "delta": metrics.delta,
                    "cvd": metrics.cvd,
                    "trade_rate": metrics.trades_per_second,
                    "trade_rate_window_seconds": metrics.window_seconds,
                    "trade_rate_sample_seconds": metrics.rate_sample_seconds,
                    "trade_rate_ready": metrics.rate_ready,
                    "volume_zscore": metrics.volume_zscore,
                    "price_source": "aggTrade",
                    "last_trade_time": event.event_time,
                    "trade_flow_snapshot_at": metrics.snapshot_generated_at,
                    "trade_flow_window_start": metrics.window_start,
                    "trade_flow_window_end": metrics.window_end,
                    "trade_flow_first_trade_time": metrics.first_trade_time,
                    "trade_flow_last_trade_time": metrics.last_trade_time,
                    "cvd_session_started_at": self.trade_flow.first_seen.get(
                        (event.market_type, event.symbol)
                    ),
                }
            )
            persist_key = (event.market_type, event.symbol)
            now_monotonic = time.monotonic()
            if now_monotonic - self._last_trade_flow_persist.get(persist_key, 0) >= 10:
                await self._queue_storage(
                    {
                        "kind": "trade_flow",
                        "market_type": event.market_type,
                        "symbol": event.symbol,
                        "event_time": event.event_time,
                        "payload": vars(metrics),
                        "value": event.price,
                    }
                )
                self._last_trade_flow_persist[persist_key] = now_monotonic
            if metrics_updated and (metrics.volume_zscore >= 3 or metrics.large_trade):
                await self._event(
                    event,
                    "volume_anomaly",
                    "قفزة حجم أو صفقة كبيرة",
                    min(95, 65 + abs(metrics.volume_zscore) * 5),
                    {
                        "volume_zscore": round(metrics.volume_zscore, 2),
                        "largest_trade": metrics.largest_trade,
                    },
                )
        elif isinstance(event, BestBidAsk):
            metrics = best_bid_ask_metrics(event)
            mid_price = (event.bid_price + event.ask_price) / 2
            self.spot_futures.ingest(
                event.market_type,
                event.symbol,
                mid_price,
                event.event_time,
                event.receive_time,
                "bookTicker_mid",
            )
            self._queue_cross_market(event.symbol)
            state.update(
                {
                    "bid": event.bid_price,
                    "ask": event.ask_price,
                    "spread": metrics.spread,
                    "spread_bps": metrics.spread_bps,
                    "imbalance": metrics.imbalance,
                    "last_book_time": event.event_time,
                    "last_book_source": "websocket",
                }
            )
            # The live state above is updated for every message. Persisting
            # every bookTicker, however, can produce thousands of redundant
            # SQLite writes per second and starve AUTO behind the write lock.
            persist_key = ("book_ticker", event.market_type, event.symbol)
            now_monotonic = time.monotonic()
            if now_monotonic - self._last_market_snapshot_persist.get(persist_key, 0) >= 1:
                await self._queue_storage(
                    {
                        "kind": "book_ticker",
                        "market_type": event.market_type,
                        "symbol": event.symbol,
                        "event_time": event.event_time,
                        "payload": {**event.model_dump(mode="json"), **vars(metrics)},
                        "value": event.bid_price,
                    }
                )
                self._last_market_snapshot_persist[persist_key] = now_monotonic
        elif isinstance(event, MarkPrice):
            self.spot_futures.ingest(
                event.market_type,
                event.symbol,
                event.mark_price,
                event.event_time,
                event.receive_time,
                "markPrice",
            )
            self._queue_cross_market(event.symbol)
            funding_metrics = self.derivatives.ingest_funding(
                event.symbol,
                event.funding_rate,
                event.event_time,
                event.next_funding_time,
            )
            state.update(
                {
                    "mark_price": event.mark_price,
                    "index_price": event.index_price,
                    "funding_rate": event.funding_rate,
                    "funding_last_update": event.event_time,
                    "price": event.mark_price,
                    "price_source": "markPrice",
                    **funding_metrics,
                }
            )
            persist_key = ("mark_price", event.market_type, event.symbol)
            now_monotonic = time.monotonic()
            if now_monotonic - self._last_market_snapshot_persist.get(persist_key, 0) >= 30:
                await self._queue_storage(
                    {
                        "kind": "mark_price",
                        "market_type": event.market_type,
                        "symbol": event.symbol,
                        "event_time": event.event_time,
                        "payload": event.model_dump(mode="json"),
                        "value": event.mark_price,
                    }
                )
                self._last_market_snapshot_persist[persist_key] = now_monotonic
        elif isinstance(event, LiquidationEvent):
            metrics = self.liquidations.ingest(
                event,
                {
                    "price_change_pct": state.get("price_change_pct"),
                    "spread_change_bps": state.get("spread_change_bps"),
                    "open_interest_change_pct": state.get("open_interest_change_pct"),
                    "quote_volume": state.get("quote_volume"),
                },
            )
            state["liquidations_1m"] = metrics["total"]
            state["liquidation_count_1m"] = metrics["windows"]["60"]["count"]
            state["last_liquidation_time"] = event.event_time
            state["liquidation_metrics"] = metrics
            await self._queue_storage(
                {
                    "kind": "liquidation",
                    "market_type": event.market_type,
                    "symbol": event.symbol,
                    "event_time": event.event_time,
                    "payload": event.model_dump(mode="json"),
                    "value": event.quote_quantity,
                }
            )
            spike, score = self.anomaly.is_spike(f"liq:{event.symbol}", metrics["total"])
            if spike:
                await self._event(
                    event, "liquidation_burst", "اندفاع تصفيات", min(95, 65 + score * 5), metrics
                )
        else:
            kind = event.__class__.__name__.lower()
            persist_key = (kind, event.market_type, event.symbol)
            now_monotonic = time.monotonic()
            if now_monotonic - self._last_market_snapshot_persist.get(persist_key, 0) >= 10:
                await self._queue_storage(
                    {
                        "kind": kind,
                        "market_type": event.market_type,
                        "symbol": event.symbol,
                        "event_time": event.event_time,
                        "payload": event.model_dump(mode="json"),
                    }
                )
                self._last_market_snapshot_persist[persist_key] = now_monotonic
        if not isinstance(event, NormalizedTrade) or metrics_updated:
            self._update_intelligence(event.market_type, event.symbol)

    async def handle_individual_trade(self, payload: dict[str, Any], market_type: str) -> None:
        event = normalize_message(payload, market_type)
        if not isinstance(event, NormalizedTrade):
            return
        state = self.latest.get((market_type, event.symbol), {})
        context = {
            "spread_bps": state.get("spread_bps"),
            "nearby_depth_usdt": (
                self.liquidity.last_results.get((market_type, event.symbol), {})
                .get("depth", {})
                .get("total_notional")
            ),
            "orderbook_quality": (
                "healthy"
                if (
                    (book := self.orderbooks.get(market_type, event.symbol))
                    and book.status == "synchronized"
                )
                else "unavailable"
            ),
        }
        candidate = self.large_trades.ingest(event, context)
        if candidate is None:
            return
        if self.large_trade_queue.full():
            self.large_trade_backpressure_count += 1
        await self.large_trade_queue.put(candidate.as_dict())

    async def large_trade_loop(self) -> None:
        while self.running or not self.large_trade_queue.empty():
            try:
                event = await asyncio.wait_for(self.large_trade_queue.get(), timeout=0.25)
            except TimeoutError:
                continue
            try:
                key = (event["market_type"], event["symbol"])
                self.latest.setdefault(key, {})["last_large_trade"] = event
                await self._queue_storage(
                    {
                        "kind": "large_trade",
                        "market_type": event["market_type"],
                        "symbol": event["symbol"],
                        "event_time": event["event_time"],
                        "payload": event,
                        "value": event["notional_usdt"],
                    }
                )
                if str(event["event_type"]).startswith("aggressive_"):
                    cluster = next(
                        (
                            row
                            for row in reversed(self.large_trades.cluster_events)
                            if row["symbol"] == event["symbol"]
                            and row["event_time"] == event["event_time"]
                        ),
                        None,
                    )
                    if cluster:
                        await self._queue_storage(
                            {
                                "kind": "trade_cluster",
                                "market_type": cluster["market_type"],
                                "symbol": cluster["symbol"],
                                "event_time": cluster["event_time"],
                                "payload": cluster,
                                "value": cluster["total_notional_usdt"],
                            }
                        )
                        if cluster["absorption"] != "unclear":
                            await self._queue_storage(
                                {
                                    "kind": "possible_absorption",
                                    "market_type": cluster["market_type"],
                                    "symbol": cluster["symbol"],
                                    "event_time": cluster["event_time"],
                                    "payload": cluster,
                                    "value": cluster["total_notional_usdt"],
                                }
                            )
            except Exception:
                self.large_trade_storage_errors += 1
                logger.exception("large_trade_processing_failed")
            finally:
                self.large_trade_queue.task_done()

    def _update_intelligence(self, market: str, symbol: str) -> None:
        state = self.latest[(market, symbol)]
        regime = detect_regime(
            0, float(state.get("volume_zscore", 0)), float(state.get("spread_bps", 0))
        )
        fresh = self.is_fresh(state.get("last_update"))
        signal = compose_signal(
            symbol,
            market,
            float(state.get("delta", 0)),
            float(state.get("volume_zscore", 0)),
            float(state.get("imbalance", 0)),
            regime,
            fresh,
        )
        state["regime"] = regime
        state["intelligence"] = signal.model_dump(mode="json")

    async def _event(
        self, source: Any, kind: str, title: str, confidence: float, evidence: dict
    ) -> None:
        event_key = (source.market_type, source.symbol, kind)
        now_monotonic = time.monotonic()
        if now_monotonic - self._last_event_emit.get(event_key, 0) < 5:
            return
        self._last_event_emit[event_key] = now_monotonic
        evidence = dict(evidence)
        dominance = self.dominance_monitor.diagnostics()
        sampled_at = dominance.get("last_sample_at")
        if isinstance(sampled_at, str):
            try:
                sampled_at = datetime.fromisoformat(sampled_at)
            except ValueError:
                sampled_at = None
        if sampled_at and sampled_at.tzinfo is None:
            sampled_at = sampled_at.replace(tzinfo=UTC)
        values = dominance.get("values", {})
        if sampled_at and datetime.now(UTC) - sampled_at <= timedelta(minutes=3):
            evidence.update(
                {
                    "BTC.D": values.get("BTC.D"),
                    "USDT.D": values.get("USDT.D"),
                    "market_cap_change_24h_pct": values.get(
                        "market_cap_change_24h_pct"
                    ),
                    "market_liquidity_regime": dominance["regime"]["label"],
                    "regime_summary": dominance["regime"]["summary"],
                    "scalping_filter": dominance["regime"]["scalping_filter"],
                    "risk_framework": self.dominance_monitor.risk_framework_note,
                }
            )
        else:
            evidence["dominance_status"] = (
                "قراءة BTC.D وUSDT.D غير متاحة أو أقدم من ثلاث دقائق."
            )
        event = MarketEvent(
            market_type=source.market_type,
            symbol=source.symbol,
            event_time=source.event_time,
            source="anomaly_engine",
            event_type=kind,
            severity="warning" if confidence < 85 else "critical",
            confidence=confidence,
            title=title,
            evidence=evidence,
        )
        await self._queue_storage(
            {
                "kind": "market_event",
                "market_type": event.market_type,
                "symbol": event.symbol,
                "event_time": event.event_time,
                "payload": event.model_dump(mode="json"),
            }
        )
        await self.alerts.publish(event, self.is_fresh(source.receive_time))

    async def poll_derivatives(self) -> None:
        previous: dict[str, tuple[float, float]] = {}
        while self.running:
            for symbol in sorted(self.deep_symbols["futures"]):
                try:
                    oi_data = await self.rest.open_interest(symbol)
                    now = datetime.now(UTC)
                    oi = float(oi_data["openInterest"])
                    state = self.latest.setdefault(("futures", symbol), {})
                    price = float(state.get("price", 0))
                    oi_metrics = self.derivatives.ingest_open_interest(
                        symbol, oi, price or None, now
                    )
                    state.update(
                        {
                            "open_interest": oi,
                            "last_rest_update": now,
                            "oi_last_update": now,
                            **oi_metrics,
                        }
                    )
                    if symbol in previous and price:
                        old_price, old_oi = previous[symbol]
                        state["open_interest_change_pct"] = (
                            (oi / old_oi - 1) * 100 if old_oi else None
                        )
                        state["price_oi_classification"] = classify_price_oi(
                            (price / old_price - 1) * 100 if old_price else 0,
                            (oi / old_oi - 1) * 100 if old_oi else 0,
                        )
                        state["derivatives_description"] = describe_derivatives(state)
                    if price:
                        previous[symbol] = (price, oi)
                    snap = OpenInterestSnapshot(
                        market_type="futures",
                        symbol=symbol,
                        event_time=now,
                        source="binance_futures_rest",
                        open_interest=oi,
                        price=price or None,
                    )
                    await self._queue_storage(
                        {
                            "kind": "open_interest",
                            "market_type": "futures",
                            "symbol": symbol,
                            "event_time": now,
                            "payload": snap.model_dump(mode="json"),
                            "value": oi,
                        }
                    )
                except Exception:
                    logger.exception("derivatives_poll_failed", extra={"symbol": symbol})
            try:
                await asyncio.sleep(self.settings.rest_poll_seconds)
            except asyncio.CancelledError:
                return

    async def refresh_light_market(self) -> None:
        markets = [
            market
            for market, enabled in (
                ("spot", self.settings.enable_spot),
                ("futures", self.settings.enable_futures),
            )
            if enabled
        ]

        async def fetch_market(
            market: str,
        ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], datetime]:
            ticker_rows, book_rows = await asyncio.gather(
                self.rest.ticker_24h(market), self.rest.book_tickers(market)
            )
            return market, ticker_rows, book_rows, datetime.now(UTC)

        snapshots = await asyncio.gather(*(fetch_market(market) for market in markets))
        for market, ticker_rows, book_rows, received_at in snapshots:
            books = {str(row["symbol"]).upper(): row for row in book_rows}
            eligible = {item.symbol for item in self.universe.active(market)}
            rows: list[dict[str, Any]] = []
            records: list[dict[str, Any]] = []
            for index, raw in enumerate(ticker_rows, start=1):
                symbol = str(raw.get("symbol", "")).upper()
                if symbol not in eligible:
                    continue
                book = books.get(symbol, {})
                bid = float(book.get("bidPrice", 0) or 0)
                ask = float(book.get("askPrice", 0) or 0)
                mid = (bid + ask) / 2 if bid and ask else 0
                spread_bps = (ask - bid) / mid * 10_000 if mid else 0
                row = {
                    "market_type": market,
                    "symbol": symbol,
                    "price": float(raw.get("lastPrice", 0) or 0),
                    "price_source": "ticker_24h",
                    "price_change_pct": float(raw.get("priceChangePercent", 0) or 0),
                    "volume_24h": float(raw.get("volume", 0) or 0),
                    "quote_volume": float(raw.get("quoteVolume", 0) or 0),
                    "trade_count_24h": int(raw.get("count", 0) or 0),
                    "bid": bid,
                    "ask": ask,
                    "spread_bps": spread_bps,
                    "last_update": received_at,
                    "ticker_last_update": received_at,
                    "last_book_time": received_at,
                    "last_book_source": "rest",
                    "last_activity_at": received_at,
                    "source": f"binance_{market}_rest_24h",
                }
                rows.append(row)
                state = self.latest.setdefault((market, symbol), {})
                state.update(row)
                if row["price"] > 0:
                    self.spot_futures.ingest(
                        market,
                        symbol,
                        row["price"],
                        received_at,
                        received_at,
                        "rest_ticker_last",
                    )
                if mid > 0:
                    self.spot_futures.ingest(
                        market,
                        symbol,
                        mid,
                        received_at,
                        received_at,
                        "rest_bookTicker_mid",
                    )
                self._queue_cross_market(symbol)
                records.append(
                    {
                        "kind": "market_snapshot",
                        "market_type": market,
                        "symbol": symbol,
                        "event_time": received_at,
                        "payload": row,
                        "value": row["price"],
                    }
                )
                if index % MARKET_REFRESH_YIELD_EVERY == 0:
                    # Keep HTTP handlers and websocket consumers responsive while
                    # ranking thousands of exchange symbols on the event loop.
                    await asyncio.sleep(0)
            ranked = self.selector.rank(rows, market)
            self.rankings[market] = ranked
            await asyncio.sleep(0)
            # Rankings and snapshots remain authoritative in memory. Their raw
            # full-universe payloads add no evidence to generated content.
        self.light_updates += 1

    async def _select_tiers(self) -> None:
        if self.settings.market_mode == "watchlist":
            for market in ("spot", "futures"):
                self.deep_symbols[market] = set(self.settings.watchlist)
        else:
            self.deep_symbols["spot"] = self.selector.select(
                self.rankings["spot"], "spot", self.settings.deep_monitor_max_spot
            )
            self.deep_symbols["futures"] = self.selector.select(
                self.rankings["futures"], "futures", self.settings.deep_monitor_max_futures
            )
        for market, maximum in (
            ("spot", self.settings.advanced_monitor_max_spot),
            ("futures", self.settings.advanced_monitor_max_futures),
        ):
            self.advanced_symbols[market] = self.selector.select_advanced(
                self.rankings[market], market, maximum
            )
            await asyncio.sleep(0)
            deep = self.deep_symbols[market]
            for index, row in enumerate(self.rankings[market], start=1):
                symbol = row["symbol"]
                tier = (
                    "advanced"
                    if symbol in self.advanced_symbols[market]
                    else ("deep" if symbol in deep else "light")
                )
                state = self.latest.setdefault((market, symbol), {})
                state.update(
                    {
                        "monitoring_score": row["monitoring_score"],
                        "monitoring_tier": tier,
                        "selection_reasons": row["selection_reasons"],
                        "rank": row["rank"],
                        "pinned": symbol in self.selector.pinned,
                        "promoted_at": self.selector.promoted_at.get((market, symbol)),
                    }
                )
                if index % MARKET_REFRESH_YIELD_EVERY == 0:
                    await asyncio.sleep(0)
        required_books = {
            (market, symbol)
            for market in ("spot", "futures")
            for symbol in self.advanced_symbols[market]
        }
        self.spot_futures.set_lead_lag_eligible(
            self.deep_symbols["spot"] & self.deep_symbols["futures"]
        )
        self.orderbooks.reconcile(required_books)

    @staticmethod
    def _chunks(symbols: set[str], size: int) -> list[list[str]]:
        ordered = sorted(set(symbols))
        return [ordered[index : index + size] for index in range(0, len(ordered), size)]

    def _start_deep_streams(self) -> None:
        for channel, (market, streams, task_name) in self._desired_deep_streams().items():
            self.deep_tasks[channel] = (
                tuple(streams),
                asyncio.create_task(
                    self.ws.connect(market, streams, channel=channel),
                    name=task_name,
                ),
            )

    def _desired_deep_streams(self) -> dict[str, tuple[str, list[str], str]]:
        desired: dict[str, tuple[str, list[str], str]] = {}
        for index, group in enumerate(
            self._chunks(self.deep_symbols["spot"], self.settings.stream_group_symbols)
        ):
            channel = f"spot_deep_{index}"
            desired[channel] = (
                "spot",
                spot_deep_streams(group),
                f"spot-deep-{index}",
            )
        for index, group in enumerate(
            self._chunks(self.advanced_symbols["spot"], self.settings.stream_group_symbols)
        ):
            channel = f"spot_depth_{index}"
            desired[channel] = (
                "spot",
                spot_depth_streams(group),
                f"spot-depth-{index}",
            )
        for index, group in enumerate(
            self._chunks(self.advanced_symbols["futures"], self.settings.stream_group_symbols)
        ):
            channel = f"futures_public_depth_{index}"
            desired[channel] = (
                "futures",
                futures_depth_streams(group),
                f"futures-depth-{index}",
            )
        for index, group in enumerate(
            self._chunks(self.deep_symbols["futures"], self.settings.stream_group_symbols)
        ):
            channel = f"futures_market_{index}"
            desired[channel] = (
                "futures",
                futures_market_streams(group),
                f"futures-deep-{index}",
            )
        return desired

    async def _replace_deep_streams(self) -> None:
        desired = self._desired_deep_streams()
        removed = [channel for channel in self.deep_tasks if channel not in desired]
        old_tasks: list[asyncio.Task] = []
        for channel in removed:
            _, task = self.deep_tasks.pop(channel)
            self.ws.subscriptions[channel] = []
            self.ws.connections[channel] = False
            task.cancel()
            old_tasks.append(task)
        if old_tasks:
            await asyncio.gather(*old_tasks, return_exceptions=True)
        replacements: dict[str, tuple[tuple[str, ...], asyncio.Task, asyncio.Task]] = {}
        for channel, (market, streams, task_name) in desired.items():
            existing = self.deep_tasks.get(channel)
            if existing and existing[0] == tuple(streams):
                continue
            new_task = asyncio.create_task(
                self.ws.connect(market, streams, channel=channel),
                name=task_name,
            )
            if existing:
                replacements[channel] = (tuple(streams), new_task, existing[1])
            else:
                self.deep_tasks[channel] = (tuple(streams), new_task)
        if replacements:
            for _ in range(100):
                if all(
                    self.ws.connected_generations.get(channel)
                    == self.ws.channel_generations.get(channel)
                    for channel in replacements
                ):
                    break
                await asyncio.sleep(0.1)
            for channel, (streams, new_task, old_task) in replacements.items():
                old_task.cancel()
                self.deep_tasks[channel] = (streams, new_task)
            await asyncio.gather(
                *(old_task for _, _, old_task in replacements.values()),
                return_exceptions=True,
            )

    async def dynamic_loop(self) -> None:
        last_universe = time.monotonic() if self.universe.active() else 0.0
        retry_delay = 5
        if self.universe.active():
            await asyncio.sleep(self.settings.ranking_refresh_seconds)
        while self.running:
            try:
                old = {market: set(items) for market, items in self.deep_symbols.items()}
                universe_missing = not self.universe.active()
                if (
                    universe_missing
                    or time.monotonic() - last_universe >= self.settings.universe_refresh_seconds
                ):
                    self.initialization_state = (
                        "retrying" if universe_missing else "refreshing_universe"
                    )
                    self.next_retry_at = None
                    markets = tuple(
                        market
                        for market, enabled in (
                            ("spot", self.settings.enable_spot),
                            ("futures", self.settings.enable_futures),
                        )
                        if enabled
                    )
                    await self.universe.refresh(markets)
                    self.spot_futures.refresh_pairs(self.universe.active())
                    await self._persist_cross_market_pairs()
                    last_universe = time.monotonic()
                await self.refresh_light_market()
                await self._select_tiers()
                if old != self.deep_symbols:
                    await self._replace_deep_streams()
                self.initialization_state = "running"
                self.next_retry_at = None
                retry_delay = 5
                await asyncio.sleep(self.settings.ranking_refresh_seconds)
            except asyncio.CancelledError:
                return
            except Exception:
                self.initialization_state = "retrying"
                self.next_retry_at = datetime.now(UTC) + timedelta(seconds=retry_delay)
                logger.exception("dynamic_refresh_failed")
                await asyncio.sleep(retry_delay)
                retry_delay = min(60, retry_delay * 2)

    async def retention_loop(self) -> None:
        interval_seconds = 3600
        while self.running:
            await asyncio.sleep(interval_seconds)
            if not self.running:
                return
            try:
                deleted = await self.database.apply_retention(
                    days=self.settings.retention_days,
                    raw_hours=self.settings.raw_market_retention_hours,
                    batch_size=500,
                )
                deleted += await self.telemetry_database.apply_retention(
                    days=self.settings.retention_days,
                    raw_hours=self.settings.raw_market_retention_hours,
                    batch_size=500,
                )
                if deleted:
                    logger.info("retention_completed", extra={"records_deleted": deleted})
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("retention_failed")

    async def _queue_storage(self, record: dict[str, Any]) -> None:
        # Raw snapshots are useful for short history, but never more important
        # than live intelligence and publishing. If SQLite falls behind, shed
        # redundant snapshots before they saturate disk and stall the API.
        # The in-memory market state has already been updated at this point.
        durable_kinds = {
            "market_event",
            "trade_cluster",
            "possible_absorption",
            "liquidation",
            "liquidation_aggregate",
            "open_interest",
            "funding_snapshot",
            "derivatives_state",
        }
        if record.get("kind") not in durable_kinds:
            self.storage_shed_count += 1
            return
        if self.storage_queue.full():
            self.storage_backpressure_count += 1
        await self.storage_queue.put(record)
        self.storage_max_queue_size = max(self.storage_max_queue_size, self.storage_queue.qsize())

    async def _persist_cross_market_pairs(self) -> None:
        now = datetime.now(UTC)
        active_symbols = {pair.symbol for pair in self.spot_futures.matcher.comparable()}
        self._cross_market_pending.intersection_update(active_symbols)
        for mapping in (
            self._last_cross_market_enqueue,
            self._last_cross_market_persist,
            self._last_cross_market_state,
        ):
            for symbol in set(mapping) - active_symbols:
                del mapping[symbol]
        for pair in self.spot_futures.matcher.pairs.values():
            await self._queue_storage(
                {
                    "kind": "spot_futures_pair",
                    "market_type": "cross_market",
                    "symbol": pair.symbol,
                    "event_time": now,
                    "payload": pair.as_dict(),
                }
            )

    def _queue_cross_market(self, symbol: str) -> None:
        symbol = symbol.upper()
        now_monotonic = time.monotonic()
        if symbol in self._cross_market_pending:
            self.spot_futures.coalesced += 1
            return
        if now_monotonic - self._last_cross_market_enqueue.get(symbol, 0) < 0.5:
            self.spot_futures.coalesced += 1
            return
        try:
            self.cross_market_queue.put_nowait(symbol)
            self._cross_market_pending.add(symbol)
            self._last_cross_market_enqueue[symbol] = now_monotonic
            self.spot_futures.high_watermark = max(
                self.spot_futures.high_watermark, self.cross_market_queue.qsize()
            )
        except asyncio.QueueFull:
            # Only a redundant calculation request is skipped; raw aggTrade samples
            # were already retained in the bounded event-time ring buffer.
            self.spot_futures.coalesced += 1

    async def cross_market_loop(self) -> None:
        while self.running or not self.cross_market_queue.empty():
            try:
                symbol = await asyncio.wait_for(self.cross_market_queue.get(), timeout=0.25)
            except TimeoutError:
                continue
            try:
                self._cross_market_pending.discard(symbol)
                state = self.spot_futures.update(symbol)
                if state.get("pair"):
                    pair = state["pair"]
                    state["flow"] = self.spot_futures.describe_flow(
                        self.latest.get(("spot", pair.get("spot_symbol") or symbol)),
                        self.latest.get(("futures", pair.get("futures_symbol") or symbol)),
                    )
                    self.spot_futures.states[symbol] = state
                state_name = str(state.get("state", ""))
                now_monotonic = time.monotonic()
                state_changed = self._last_cross_market_state.get(symbol) != state_name
                persist_due = now_monotonic - self._last_cross_market_persist.get(symbol, 0) >= 60
                if state.get("readiness") in {"ready", "warming_up"} and (
                    state_changed or persist_due
                ):
                    await self._queue_storage(
                        {
                            "kind": "cross_market_state",
                            "market_type": "cross_market",
                            "symbol": symbol,
                            "event_time": datetime.now(UTC),
                            "payload": state,
                            "value": state.get("basis", {}).get("basis_pct"),
                        }
                    )
                    self._last_cross_market_state[symbol] = state_name
                    self._last_cross_market_persist[symbol] = now_monotonic
            except asyncio.CancelledError:
                raise
            except Exception:
                self.cross_market_storage_errors += 1
                logger.exception("cross_market_processing_failed", extra={"symbol": symbol})
            finally:
                self.cross_market_queue.task_done()

    async def storage_loop(self) -> None:
        while self.running or not self.storage_queue.empty():
            batch: list[dict[str, Any]] = []
            try:
                first = await asyncio.wait_for(self.storage_queue.get(), timeout=0.25)
                batch.append(first)
            except TimeoutError:
                continue
            try:
                deadline = time.monotonic() + 0.05
                while len(batch) < STORAGE_BATCH_SIZE and time.monotonic() < deadline:
                    try:
                        batch.append(self.storage_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break
                await self.telemetry_database.save_many(batch)
            except asyncio.CancelledError:
                if batch:
                    try:
                        await self.telemetry_database.save_many(batch)
                    except Exception:
                        logger.exception("storage_flush_failed")
                raise
            except Exception:
                logger.exception("storage_batch_failed")
            finally:
                for _ in batch:
                    self.storage_queue.task_done()

    async def liquidity_loop(self) -> None:
        while self.running:
            try:
                key = await asyncio.wait_for(self.liquidity_queue.get(), timeout=0.2)
            except TimeoutError:
                continue
            try:
                snapshot = self._liquidity_latest.pop(key, None)
                self._liquidity_pending.discard(key)
                if snapshot is None:
                    continue
                metrics = snapshot.metrics()
                analysis = self.liquidity.analyze(snapshot, metrics=metrics)
                state = self.latest.setdefault(key, {})
                state["orderbook_metrics"] = metrics.as_dict() if metrics else None
                state["liquidity"] = analysis
                now_monotonic = time.monotonic()
                if metrics and now_monotonic - self._last_orderbook_persist.get(key, 0) >= 60:
                    now = datetime.now(UTC)
                    records = [
                        {
                            "kind": "liquidity_metrics",
                            "market_type": key[0],
                            "symbol": key[1],
                            "event_time": now,
                            "payload": {
                                "metrics": metrics.as_dict(),
                                "slippage": analysis["slippage"],
                                "book_generation": analysis["book_generation"],
                            },
                            "value": metrics.mid_price,
                        },
                        {
                            "kind": "liquidity_shift",
                            "market_type": key[0],
                            "symbol": key[1],
                            "event_time": now,
                            "payload": analysis["shift"] or {},
                        },
                    ]
                    try:
                        liquidity_records = [
                            {
                                **record,
                                "status": record["payload"].get("status"),
                                "wall_id": record["payload"].get("wall_id"),
                            }
                            for record in records
                        ]
                        await self.telemetry_database.save_liquidity_many(
                            liquidity_records
                        )
                        await asyncio.sleep(0)
                    except Exception:
                        self.liquidity_storage_errors += 1
                        logger.exception("liquidity_storage_failed")
                    self._last_orderbook_persist[key] = now_monotonic
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("liquidity_processing_failed")
            finally:
                self.liquidity_queue.task_done()

    def is_fresh(self, timestamp: datetime | None) -> bool:
        if not timestamp:
            return False
        return (datetime.now(UTC) - timestamp).total_seconds() <= self.settings.stale_after_seconds

    def health(self) -> dict[str, Any]:
        health_started = time.perf_counter()
        health_components: dict[str, float] = {}
        now = datetime.now(UTC)
        websocket_live = any(
            value
            for key, value in self.ws.connections.items()
            if key not in {"spot", "futures", "futures_market", "futures_public"}
        ) or (
            self.ws.last_message is not None
            and (now - self.ws.last_message).total_seconds() <= self.settings.stale_after_seconds
        )
        last_message_age = (
            max(0.0, (now - self.ws.last_message).total_seconds()) if self.ws.last_message else None
        )
        market_data_valid = any(
            self.is_fresh(state.get("last_update")) for state in self.latest.values()
        )
        if not self.running:
            status = "unavailable"
        elif not self.latest and (now - self.started_at).total_seconds() < 120:
            status = "starting"
        elif (
            self.rest.ok
            and websocket_live
            and market_data_valid
            and (
                last_message_age is not None
                and last_message_age <= self.settings.stale_after_seconds
            )
        ):
            status = "healthy"
        elif self.latest and (self.rest.ok or websocket_live or market_data_valid):
            status = "degraded"
        else:
            status = "unavailable"
        component_started = time.perf_counter()
        orderbook_health = self.orderbooks.diagnostics()
        health_components["orderbooks"] = round((time.perf_counter() - component_started) * 1000, 2)
        component_started = time.perf_counter()
        liquidity_health = self.liquidity.diagnostics()
        health_components["liquidity"] = round((time.perf_counter() - component_started) * 1000, 2)
        component_started = time.perf_counter()
        websocket_diagnostics = self.ws.diagnostics()
        health_components["websocket"] = round((time.perf_counter() - component_started) * 1000, 2)
        component_started = time.perf_counter()
        large_trade_health = self.large_trades.diagnostics()
        health_components["large_trades"] = round((time.perf_counter() - component_started) * 1000, 2)
        component_started = time.perf_counter()
        liquidation_health = self.liquidations.diagnostics()
        health_components["liquidations"] = round((time.perf_counter() - component_started) * 1000, 2)
        component_started = time.perf_counter()
        derivatives_health = self.derivatives.diagnostics()
        health_components["derivatives"] = round((time.perf_counter() - component_started) * 1000, 2)
        component_started = time.perf_counter()
        cross_market_health = self.spot_futures.diagnostics(self.cross_market_queue.qsize())
        health_components["cross_market"] = round((time.perf_counter() - component_started) * 1000, 2)
        cross_market_health["storage_errors"] = self.cross_market_storage_errors
        force_order_connected = any(
            connected
            and any("forceOrder" in stream for stream in self.ws.subscriptions.get(key, []))
            for key, connected in self.ws.connections.items()
        )
        return {
            "status": status,
            "started_at": self.started_at.isoformat(),
            "rest_ok": self.rest.ok,
            "last_rest_error": self.rest.last_error,
            "last_rest_attempt": (
                self.rest.last_attempt.isoformat() if self.rest.last_attempt else None
            ),
            "next_retry_at": self.next_retry_at.isoformat() if self.next_retry_at else None,
            "initialization_state": self.initialization_state,
            "websocket_live": websocket_live,
            "market_data_valid": market_data_valid,
            "last_message_age_seconds": last_message_age,
            "websocket": self.ws.connections,
            "messages": self.ws.messages,
            "errors": self.ws.errors + self.rest.errors,
            "reconnects": self.ws.reconnects,
            "dropped_messages": self.ws.dropped,
            "queue_size": websocket_diagnostics["queue"]["size"],
            "queue_dropped_by_stream": websocket_diagnostics["stream_totals"],
            "queue_details": websocket_diagnostics["queue"],
            "storage_queue_size": self.storage_queue.qsize(),
            "storage_queue_capacity": self.storage_queue.maxsize,
            "storage_queue_high_watermark": self.storage_max_queue_size,
            "storage_backpressure_count": self.storage_backpressure_count,
            "storage_shed_count": self.storage_shed_count,
            "storage_errors": (
                self.database.errors + self.telemetry_database.errors
            ),
            **self.database.storage_health(),
            "telemetry_database": self.telemetry_database.storage_health(),
            "last_message": self.ws.last_message.isoformat() if self.ws.last_message else None,
            "orderbooks": {key: value for key, value in orderbook_health.items() if key != "books"},
            "large_trade_engine_status": large_trade_health["status"],
            "large_trade_baselines_ready": large_trade_health["baselines_ready"],
            "large_trade_queue": self.large_trade_queue.qsize(),
            "large_trade_drops": large_trade_health["dropped"],
            "liquidation_stream_status": ("healthy" if force_order_connected else "starting"),
            "liquidation_events_recent": (
                self.is_fresh(self.liquidations.last_event_time)
                if self.liquidations.last_event_time
                else False
            ),
            "liquidation_queue": self.ws.critical_queue.qsize(),
            "liquidation_drops": liquidation_health["dropped"],
            "derivatives_engine_status": derivatives_health["status"],
            "oi_symbols_tracked": derivatives_health["oi_symbols_tracked"],
            "oi_last_update": derivatives_health["oi_last_update"],
            "funding_last_update": derivatives_health["funding_last_update"],
            "derivatives_queue": self.ws.derivatives_queue.qsize(),
            "derivatives_drops": derivatives_health["dropped"],
            "phase23_last_update": max(
                (
                    timestamp
                    for timestamp in (
                        self.large_trades.last_event_time,
                        self.liquidations.last_event_time,
                        self.derivatives.last_oi_update,
                        self.derivatives.last_funding_update,
                    )
                    if timestamp is not None
                ),
                default=None,
            ),
            "large_trade_processor_status": "running",
            "advanced_tier_status": (
                "running"
                if self.advanced_symbols["spot"] or self.advanced_symbols["futures"]
                else "waiting"
            ),
            "depth_queue_utilization": (
                sum(queue.qsize() for queue in self.ws.depth_queues)
                / (self.settings.queue_size * len(self.ws.depth_queues))
            ),
            "depth_processing_latency_ms": self.orderbooks.processing_latency_ms,
            **liquidity_health,
            "synchronized_books_used": orderbook_health["synchronized"],
            "liquidity_queue_size": self.liquidity_queue.qsize(),
            "liquidity_queue_capacity": self.liquidity_queue.maxsize,
            "liquidity_processing_latency": self.liquidity.processing_latency_ms,
            "liquidity_drops": self.liquidity_drops,
            "liquidity_storage_errors": self.liquidity_storage_errors,
            "cross_market": cross_market_health,
            "intelligence_reports": self.evidence_fusion.diagnostics(),
            "health_component_ms": health_components,
            "event_loop_lag_ms": self.event_loop_lag_ms,
            "event_loop_lag_max_ms": self.event_loop_lag_max_ms,
            "health_calculation_ms": round(
                (time.perf_counter() - health_started) * 1000, 2
            ),
        }
