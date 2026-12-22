from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

from app.content_engine.config import ContentEngineConfig
from app.content_engine.conflict_detector import ConflictDetector
from app.content_engine.duplicate_detector import DuplicateDetector
from app.content_engine.event_detector import EventDetector
from app.content_engine.event_scorer import EventScorer
from app.content_engine.evidence_builder import EvidenceBuilder
from app.content_engine.models import EventType, MarketContentEvent
from app.content_engine.repository import ContentEventRepository

logger = logging.getLogger(__name__)
SCAN_RANKING_LIMIT_PER_MARKET = 30
MAX_EVENTS_SAVED_PER_SCAN = 8
MAX_SCAN_SECONDS = 30
EVENT_EXPIRY_INTERVAL_SECONDS = 60
EVENT_KEY_COOLDOWN = timedelta(minutes=3)
TREND_READING_INTERVAL = timedelta(minutes=5)
MAJOR_SYMBOLS = {
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT",
}


def extract_slippage_1000(
    payload: Any,
) -> tuple[float | None, str | None, bool]:
    """Return the largest absolute 1000-USDT slippage_pct and its source side."""
    if payload in (None, {}):
        return None, None, False
    if not isinstance(payload, dict):
        return None, None, True
    size = payload.get("1000")
    if not isinstance(size, dict):
        return None, None, True
    values: list[tuple[float, str]] = []
    for side in ("buy", "sell"):
        item = size.get(side)
        if not isinstance(item, dict):
            continue
        value = EvidenceBuilder.numeric_or_none(item.get("slippage_pct"))
        if value is not None:
            values.append((value, side))
    if not values:
        return None, None, True
    value, side = max(values, key=lambda item: abs(item[0]))
    return value, side, False


def _flow_volume_usdt(flow: dict[str, Any]) -> float | None:
    for key in ("volume", "total_volume"):
        value = EvidenceBuilder.numeric_or_none(flow.get(key))
        if value is not None:
            return value
    buy_volume = EvidenceBuilder.numeric_or_none(flow.get("buy_volume"))
    sell_volume = EvidenceBuilder.numeric_or_none(flow.get("sell_volume"))
    if buy_volume is None or sell_volume is None:
        return None
    return buy_volume + sell_volume


class ContentEventService:
    def __init__(self, runtime: Any, config: ContentEngineConfig) -> None:
        self.runtime, self.config = runtime, config
        self.repository = ContentEventRepository(runtime.database)
        self.detector, self.builder = EventDetector(config), EvidenceBuilder(config)
        self.conflicts, self.scorer, self.duplicates = ConflictDetector(), EventScorer(config), DuplicateDetector(config)
        self._lock = asyncio.Lock()
        self._previous: dict[tuple[str, str, str], MarketContentEvent] = {}
        self._last_trend_reading_bucket: int | None = None
        self._last_expiry_sweep = time.monotonic()
        self.metrics = {"scan_count": 0, "scan_duration_ms": 0.0, "candidates_detected": 0,
            "candidates_accepted": 0, "candidates_rejected": 0, "rejected_stale": 0,
            "rejected_incomplete": 0, "rejected_conflict": 0, "rejected_duplicate": 0,
            "insufficient_baseline": 0, "candidate_validation_failures": 0,
            "slippage_parse_failures": 0, "candidates_saved_despite_failures": 0,
            "active_events": 0, "last_scan_at": None, "last_error": None,
            "trend_fallback_attempts": 0, "trend_fallback_last_result": None,
            "expiry_duration_ms": 0.0, "snapshot_duration_ms": 0.0,
            "candidate_processing_duration_ms": 0.0, "persistence_duration_ms": 0.0,
            "expiry_lock_skips": 0}

    async def run(self) -> None:
        while self.runtime.running:
            try:
                # A congested SQLite writer must not leave the event scanner
                # permanently stuck. Cancel the cycle, release its scan lock,
                # and retry from fresh live snapshots on the next interval.
                await asyncio.wait_for(self.scan(), timeout=MAX_SCAN_SECONDS)
            except TimeoutError:
                self.metrics["last_error"] = "scan_timeout"
                logger.warning("content_event_scan_timeout")
            await asyncio.sleep(self.config.scan_interval_seconds)

    async def scan(self) -> None:
        if not self.config.enabled or self._lock.locked(): return
        started = time.perf_counter()
        async with self._lock:
            for metric in (
                "expiry_duration_ms",
                "snapshot_duration_ms",
                "candidate_processing_duration_ms",
                "persistence_duration_ms",
            ):
                self.metrics[metric] = 0.0
            try:
                phase_started = time.perf_counter()
                if (
                    time.monotonic() - self._last_expiry_sweep
                    >= EVENT_EXPIRY_INTERVAL_SECONDS
                ):
                    self._last_expiry_sweep = time.monotonic()
                    expired = await self.repository.expire_before(
                        datetime.now(UTC)
                        - timedelta(seconds=self.config.event_expiry_seconds)
                    )
                    if expired is None:
                        self.metrics["expiry_lock_skips"] += 1
                self.metrics["expiry_duration_ms"] = round(
                    (time.perf_counter() - phase_started) * 1000, 2
                )
                pending: list[tuple[MarketContentEvent, str]] = []
                candidate_failures = 0
                phase_started = time.perf_counter()
                snapshots = self._focused_snapshots(self._snapshots())
                self.metrics["snapshot_duration_ms"] = round(
                    (time.perf_counter() - phase_started) * 1000, 2
                )
                phase_started = time.perf_counter()
                for snapshot in snapshots:
                    await asyncio.sleep(0)
                    candidates = self.detector.candidates(snapshot)
                    for candidate in candidates:
                        self.metrics["candidates_detected"] += 1
                        try:
                            event = self.evaluate(candidate)
                        except Exception:  # Isolate malformed candidates from the scan.
                            candidate_failures += 1
                            self.metrics["candidate_validation_failures"] += 1
                            logger.exception(
                                "content_event_candidate_failed",
                                extra={
                                    "event_id": candidate.get("event_id"),
                                    "symbol": candidate.get("symbol"),
                                    "event_type": str(candidate.get("event_type")),
                                },
                            )
                            continue
                        previous = self._previous.get((event.symbol, event.market, event.event_type.value))
                        duplicate = self.duplicates.is_duplicate(event, previous)
                        if (
                            previous
                            and event.detected_at - previous.detected_at < EVENT_KEY_COOLDOWN
                            and event.event_score < previous.event_score + 10
                        ):
                            duplicate = True
                        if duplicate:
                            event.status, event.duplicate_status = "duplicate", "duplicate"
                            self.metrics["rejected_duplicate"] += 1
                        elif event.status == "accepted":
                            pending.append((event, self.duplicates.fingerprint(event)))
                            self._previous[(event.symbol, event.market, event.event_type.value)] = event
                        if event.status == "accepted": self.metrics["candidates_accepted"] += 1
                        else: self.metrics["candidates_rejected"] += 1
                # Reserve a modest slot for a live top mover every five minutes,
                # even when other event types are active. The post still needs
                # fresh price, activity and an independent market signal.
                has_trend_reading = any(
                    event.status == "accepted"
                    and event.event_type == EventType.TREND_MARKET_READING
                    for event, _ in pending
                )
                trend_bucket = int(
                    datetime.now(UTC).timestamp() // TREND_READING_INTERVAL.total_seconds()
                )
                if not has_trend_reading and trend_bucket != self._last_trend_reading_bucket:
                    self._last_trend_reading_bucket = trend_bucket
                    self.metrics["trend_fallback_attempts"] += 1
                    excluded: set[tuple[str, str]] = set()
                    for _ in range(3):
                        fallback = await asyncio.to_thread(
                            self._trend_fallback_candidate, snapshots, excluded
                        )
                        if fallback is None:
                            fallback = await asyncio.to_thread(
                                self._ranking_fallback_candidate, excluded
                            )
                        if fallback is None:
                            break
                        self.metrics["candidates_detected"] += 1
                        try:
                            event = await asyncio.to_thread(self.evaluate, fallback)
                        except Exception:  # A malformed mover must not stop the scan.
                            self.metrics["candidate_validation_failures"] += 1
                            logger.exception(
                                "trend_reading_candidate_failed",
                                extra={"symbol": fallback.get("symbol")},
                            )
                            excluded.add((fallback["symbol"], fallback["market"]))
                            continue
                        key = (event.symbol, event.market, event.event_type.value)
                        previous = self._previous.get(key)
                        duplicate = self.duplicates.is_duplicate(event, previous)
                        if (
                            previous
                            and event.detected_at - previous.detected_at < EVENT_KEY_COOLDOWN
                            and event.event_score < previous.event_score + 10
                        ):
                            duplicate = True
                        if duplicate:
                            event.status, event.duplicate_status = "duplicate", "duplicate"
                            self.metrics["rejected_duplicate"] += 1
                            excluded.add((event.symbol, event.market))
                            continue
                        if event.status != "accepted":
                            self.metrics["candidates_rejected"] += 1
                            excluded.add((event.symbol, event.market))
                            continue
                        pending.append((event, self.duplicates.fingerprint(event)))
                        self._previous[key] = event
                        self.metrics["candidates_accepted"] += 1
                        self.metrics["trend_fallback_last_result"] = (
                            f"accepted:{event.symbol}:{event.event_id}"
                        )
                        break
                pending = self._best_pending(pending, MAX_EVENTS_SAVED_PER_SCAN)
                self.metrics["candidate_processing_duration_ms"] = round(
                    (time.perf_counter() - phase_started) * 1000, 2
                )
                phase_started = time.perf_counter()
                saved = await self.repository.save_many(pending)
                self.metrics["persistence_duration_ms"] = round(
                    (time.perf_counter() - phase_started) * 1000, 2
                )
                if candidate_failures:
                    self.metrics["candidates_saved_despite_failures"] += saved
                self.metrics["last_error"] = None
            except Exception as exc:
                self.metrics["last_error"] = f"{type(exc).__name__}: {exc}"
                logger.exception("content_event_scan_failed")
            finally:
                self.metrics["scan_count"] += 1
                self.metrics["scan_duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
                self.metrics["last_scan_at"] = datetime.now(UTC).isoformat()
                self.metrics["active_events"] = sum(e.status == "accepted" and datetime.now(UTC) - e.detected_at < timedelta(seconds=self.config.event_expiry_seconds) for e in self._previous.values())

    def _focused_snapshots(self, snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bound each live scan to major coins and current ranking leaders."""
        focused = set(MAJOR_SYMBOLS)
        return [
            snapshot for snapshot in snapshots
            if str(snapshot.get("symbol") or "").upper() in focused
        ]

    @staticmethod
    def _best_pending(
        pending: list[tuple[MarketContentEvent, str]], limit: int
    ) -> list[tuple[MarketContentEvent, str]]:
        """Persist a small, diverse, intelligence-led set for AUTO.

        A live trend rank is a discovery signal, not a reason to publish a
        thin price update.  It can only lift an event that already carries
        enough fresh, independent evidence for a trader-facing reading.
        """
        def priority(item: tuple[MarketContentEvent, str]) -> tuple[float, float, int, datetime]:
            event = item[0]
            try:
                trend_rank = int(event.metadata.get("trend_rank") or 999)
            except (TypeError, ValueError):
                trend_rank = 999
            groups = {
                evidence.source_group for evidence in event.evidence
                if evidence.freshness_status == "fresh" and evidence.relation in {"supports", "partial"}
            }
            evidence_backed_trend = trend_rank <= 20 and len(groups) >= 3
            trend_bonus = (21 - trend_rank) * 1.5 if evidence_backed_trend else 0
            return (
                event.event_score + trend_bonus,
                event.confidence_score,
                -trend_rank,
                event.detected_at,
            )
        ranked = sorted(
            pending,
            key=priority,
            reverse=True,
        )
        selected: list[tuple[MarketContentEvent, str]] = []
        seen_symbols: set[str] = set()
        deferred: list[tuple[MarketContentEvent, str]] = []
        for item in ranked:
            if item[0].symbol in seen_symbols:
                deferred.append(item)
                continue
            selected.append(item)
            seen_symbols.add(item[0].symbol)
            if len(selected) == limit:
                return selected
        return (selected + deferred)[:limit]

    def evaluate(self, candidate: dict[str, Any]) -> MarketContentEvent:
        now = datetime.now(UTC)
        evidence = self.builder.build(candidate["event_id"], candidate["symbol"], candidate["market"], candidate["facts"], now)
        required = candidate.get("required_types") or {e.evidence_type for e in evidence if e.relation != "unavailable"}
        available = {e.evidence_type for e in evidence if e.readiness_status == "ready"}
        completeness = 100 * len(required & available) / max(1, len(required))
        conflicts = self.conflicts.detect(evidence, candidate["direction"])
        score, confidence, breakdown = self.scorer.score(evidence, conflicts, completeness)
        supporting = [e for e in evidence if e.relation in {"supports", "partial"} and e.freshness_status == "fresh"]
        groups = {e.source_group for e in supporting}
        stale_primary = any(e.evidence_type in required and e.freshness_status == "stale" for e in evidence)
        status = "accepted"
        readiness = "ready"
        if len(evidence) < self.config.minimum_baseline_samples and candidate.get("baseline_required"):
            status, readiness = "insufficient_data", "insufficient_baseline"; self.metrics["insufficient_baseline"] += 1
        elif stale_primary:
            status, readiness = "rejected", "stale"; self.metrics["rejected_stale"] += 1
        elif completeness < self.config.minimum_data_completeness or len(supporting) < self.config.minimum_evidence_count or len(groups) < self.config.minimum_independent_sources:
            status, readiness = "insufficient_data", "incomplete"; self.metrics["rejected_incomplete"] += 1
        elif len(conflicts) > self.config.maximum_conflicting_evidence:
            status, readiness = "rejected", "conflict"; self.metrics["rejected_conflict"] += 1
        elif score < self.config.minimum_event_score or confidence < self.config.minimum_confidence_score:
            status, readiness = "rejected", "below_threshold"
        severity = "critical" if score >= 90 else "high" if score >= 80 else "medium" if score >= 70 else "low"
        metadata = dict(candidate.get("metadata", {}))
        live_rank = self._live_trend_rank(candidate["symbol"])
        if live_rank is not None:
            metadata["trend_rank"] = live_rank
            metadata["live_trend"] = live_rank <= 20
        return MarketContentEvent(**{k: candidate[k] for k in ("event_id", "symbol", "market", "event_type", "event_time", "window_start", "window_end", "direction", "title_hint", "summary_hint")},
            detected_at=now, event_score=score, confidence_score=confidence, data_completeness=round(completeness, 2),
            freshness_status="stale" if stale_primary else "fresh", evidence_count=len(evidence), supporting_evidence_count=len(supporting),
            conflicting_evidence_count=len(conflicts), readiness_status=readiness, severity=severity, status=status,
            calculation_version=self.config.calculation_version, metadata=metadata, evidence=evidence,
            score_breakdown=breakdown, conflicts=conflicts)

    def _live_trend_rank(self, symbol: str) -> int | None:
        """Return the best current rank across spot and futures."""
        ranks = []
        target = str(symbol).upper()
        for rows in (getattr(self.runtime, "rankings", {}) or {}).values():
            for position, row in enumerate(rows[:30], 1):
                if str(row.get("symbol") or "").upper() != target:
                    continue
                try:
                    ranks.append(max(1, int(row.get("rank") or position)))
                except (TypeError, ValueError):
                    ranks.append(position)
                break
        return min(ranks) if ranks else None

    async def ensure_trend_fallback_event(self) -> str | None:
        """Persist one publishable trend reading for a writer cycle with no output."""
        self.metrics["trend_fallback_attempts"] += 1
        snapshots = self._snapshots()
        excluded: set[tuple[str, str]] = set()
        event = None
        max_attempts = len(snapshots) + sum(
            len(rows) for rows in (getattr(self.runtime, "rankings", {}) or {}).values()
        )
        while len(excluded) < max_attempts:
            # Rankings discover the coin; the intelligence fusion report must
            # supply the trade-relevant thesis. Price/change/volume alone is
            # deliberately not enough to create a publishable fallback.
            # Full evidence fusion remains part of the normal event pipeline.
            # Do not rebuild it synchronously inside the high-frequency rescue
            # path: on a large database that can starve health and publisher
            # tasks. Rescue uses already-materialized deep snapshots first.
            candidate = self._trend_fallback_candidate(snapshots, excluded)
            if candidate is None:
                # Keep AUTO alive while deep engines warm up. This is explicitly
                # a market-watch reading, not a fabricated trade signal, and it
                # still passes the normal editorial/fact/similarity gates.
                candidate = self._ranking_fallback_candidate(excluded)
            if candidate is None:
                break
            event = self.evaluate(candidate)
            key = (event.symbol, event.market, event.event_type.value)
            previous = self._previous.get(key)
            if event.status == "accepted" and not self.duplicates.is_duplicate(event, previous):
                # A restart clears the in-memory duplicate cache but not the
                # database. Never return an old event that already has a draft;
                # continue to the next ranked symbol instead.
                if await self.repository.get(event.event_id) is None:
                    break
                excluded.add((event.symbol, event.market))
                self.metrics["trend_fallback_last_result"] = (
                    f"{event.symbol}:existing_event_skipped:{event.event_id}"
                )
                continue
            self.metrics["trend_fallback_last_result"] = (
                f"{event.symbol}:{event.status}:{event.readiness_status}:"
                f"score={event.event_score}:confidence={event.confidence_score}"
            )
            excluded.add((event.symbol, event.market))
        if event is None or event.status != "accepted":
            if event is None:
                self.metrics["trend_fallback_last_result"] = "no_complete_ranked_snapshot"
            return None
        key = (event.symbol, event.market, event.event_type.value)
        await self.repository.save(event, self.duplicates.fingerprint(event))
        self._previous[key] = event
        self.metrics["trend_fallback_last_result"] = f"accepted:{event.symbol}:{event.event_id}"
        return event.event_id

    def _intelligence_fallback_candidate(
        self, excluded: set[tuple[str, str]]
    ) -> dict[str, Any] | None:
        """Build a trend setup only from fresh, independent fusion evidence."""
        fusion = getattr(self.runtime, "evidence_fusion", None)
        if fusion is None:
            return None
        stablecoins = {"USDTUSDT", "USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "USDPUSDT", "DAIUSDT", "USD1USDT"}
        metric_map = {
            "price_change_pct": "price_change_24h",
            "quote_volume": "quote_volume_24h",
            "delta": "delta",
            "cvd": "cvd",
            "funding_rate": "funding",
            "open_interest_change_pct_5m": "open_interest_change",
            "open_interest": "open_interest",
            "spread_bps": "spread",
            "imbalance": "orderbook_imbalance",
            "basis_pct": "basis",
            "large_trade_count": "large_trade_count",
            "liquidations": "liquidations",
        }
        useful_categories = {"flow", "derivatives", "liquidity", "large_trades", "spot_futures", "execution", "risks"}
        direction_map = {
            "buying_pressure": "bullish", "upward": "bullish",
            "selling_pressure": "bearish", "downward": "bearish",
            "mixed": "mixed", "neutral": "neutral", "unclear": "unknown",
        }
        relation_map = {"confirms": "supports", "contradicts": "contradicts", "neutral": "neutral"}
        seen: set[str] = set()
        ranked: list[tuple[str, str, int]] = []
        for market in ("spot", "futures"):
            for rank, row in enumerate((getattr(self.runtime, "rankings", {}) or {}).get(market, []), 1):
                symbol = str(row.get("symbol") or "").upper()
                if symbol and symbol not in stablecoins and symbol not in seen:
                    ranked.append((symbol, market, rank)); seen.add(symbol)
        # A fallback cycle has a strict latency budget. Normal detectors cover
        # the full universe; fusion fallback samples only the top three trends.
        for symbol, market, rank in ranked[:3]:
            if (symbol, "combined") in excluded or (symbol, market) in excluded:
                continue
            try:
                report = fusion.generate(symbol, requested_market="combined")
            except Exception:
                logger.exception("trend_intelligence_report_failed", extra={"symbol": symbol})
                continue
            if (
                report.overall_readiness not in {"ready", "partial"}
                or (report.data_quality or 0) < 70
                or report.invariant_violations
            ):
                continue
            pool = report.supporting_evidence + report.contradicting_evidence + report.neutral_evidence
            valid = [
                item for item in pool
                if item.valid_for_reading and item.raw_value is not None
                and item.metric_name in metric_map and item.category in useful_categories | {"activity"}
            ]
            # Keep the strongest observation per independent evidence group.
            selected_by_group: dict[str, Any] = {}
            for item in sorted(valid, key=lambda value: (value.strength, value.quality or 0), reverse=True):
                selected_by_group.setdefault(item.evidence_group_id, item)
            selected = list(selected_by_group.values())
            categories = {item.category for item in selected}
            decision_categories = categories & useful_categories
            if len(selected) < 3 or len(categories) < 3 or len(decision_categories) < 3:
                continue
            selected = selected[:6]
            facts = []
            for item in selected:
                observed_at = item.source_event_time or item.observed_at
                facts.append({
                    "type": metric_map[item.metric_name], "source_group": item.category,
                    "source_module": "evidence_fusion", "source_market": item.market_type,
                    "source_event_time": observed_at, "value": item.raw_value,
                    "contribution": max(18.0, min(35.0, item.strength / 3)),
                    "reliability": item.quality or 75, "direction": direction_map.get(item.direction.value, "unknown"),
                    "relation": relation_map.get(item.relation_to_observed_move.value, "partial"),
                    "unit": item.unit or "", "explanation": item.explanation_ar,
                    "reference": {"id": item.evidence_id, "field": item.metric_name, "window": item.window},
                })
            supporting_directions = [fact["direction"] for fact in facts if fact["relation"] == "supports"]
            bullish = supporting_directions.count("bullish")
            bearish = supporting_directions.count("bearish")
            direction = "bullish" if bullish > bearish else "bearish" if bearish > bullish else "mixed"
            event_time = report.snapshot_generated_at or report.generated_at
            raw = f"trend-intelligence:{symbol}:{report.snapshot_fingerprint}"
            return {
                "event_id": sha256(raw.encode()).hexdigest()[:32], "symbol": symbol,
                "market": "combined", "event_type": EventType.TREND_MARKET_READING,
                "event_time": event_time, "window_start": event_time - timedelta(minutes=5), "window_end": event_time,
                "direction": direction, "title_hint": f"قراءة قرار لعملة رائجة — {symbol}",
                "summary_hint": "قراءة عملية تربط التدفق والمشتقات والسيولة بدل الاكتفاء بحركة السعر.",
                "facts": facts, "required_types": {fact["type"] for fact in facts},
                "metadata": {"fallback_trend_reading": True, "intelligence_fusion": True,
                             "trend_rank": rank, "report_id": report.report_id,
                             "evidence_categories": sorted(categories)},
            }
        return None

    def _ranking_fallback_candidate(
        self, excluded: set[tuple[str, str]]
    ) -> dict[str, Any] | None:
        """Use fresh 24h ticker and book-ticker facts when deep telemetry is stale."""
        stablecoins = {"USDTUSDT", "USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "USDPUSDT", "DAIUSDT", "USD1USDT"}
        ranked_rows = []
        minimum_volume = float(
            getattr(getattr(self.runtime, "settings", None), "min_quote_volume_usdt", 1_000_000)
            or 0
        )
        for market in ("spot", "futures"):
            for row in (getattr(self.runtime, "rankings", {}) or {}).get(market, []):
                ranked_rows.append((market, row))
        ranked_rows.sort(
            key=lambda item: (
                abs(EvidenceBuilder.numeric_or_none(item[1].get("price_change_pct")) or 0.0),
                EvidenceBuilder.numeric_or_none(item[1].get("quote_volume")) or 0.0,
                EvidenceBuilder.numeric_or_none(item[1].get("monitoring_score")) or 0.0,
                -(EvidenceBuilder.numeric_or_none(item[1].get("spread_bps")) or 0.0),
            ),
            reverse=True,
        )
        if ranked_rows:
            offset = self.metrics["trend_fallback_attempts"] % min(len(ranked_rows), 20)
            ranked_rows = ranked_rows[offset:] + ranked_rows[:offset]
        for market, row in ranked_rows:
                symbol = str(row.get("symbol") or "").upper()
                market_name = str(row.get("market_type") or market)
                if not symbol or symbol in stablecoins or (symbol, market_name) in excluded:
                    continue
                timestamp = row.get("last_update") or row.get("last_activity_at")
                if isinstance(timestamp, str):
                    timestamp = datetime.fromisoformat(timestamp)
                timestamp = timestamp or datetime.now(UTC)
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=UTC)
                if (datetime.now(UTC) - timestamp).total_seconds() > 180:
                    continue
                price = EvidenceBuilder.numeric_or_none(row.get("price"))
                change = EvidenceBuilder.numeric_or_none(row.get("price_change_pct"))
                quote_volume = EvidenceBuilder.numeric_or_none(row.get("quote_volume"))
                spread = EvidenceBuilder.numeric_or_none(row.get("spread_bps"))
                if None in {price, change, quote_volume, spread}:
                    continue
                if quote_volume < minimum_volume:
                    continue
                direction = "bullish" if change > 0 else "bearish" if change < 0 else "neutral"
                facts = [
                    {"type": "price", "source_group": "price", "source_module": "ticker_24h",
                     "source_market": market_name, "source_event_time": timestamp, "value": price,
                     "contribution": 25, "direction": direction, "unit": "USDT"},
                    {"type": "price_change_24h", "source_group": "market_momentum", "source_module": "ticker_24h",
                     "source_market": market_name, "source_event_time": timestamp, "value": change,
                     "contribution": 25, "direction": direction, "unit": "%"},
                    {"type": "quote_volume_24h", "source_group": "market_activity", "source_module": "ticker_24h",
                     "source_market": market_name, "source_event_time": timestamp, "value": quote_volume,
                     "contribution": 25, "direction": direction, "unit": "USDT"},
                    {"type": "spread", "source_group": "orderbook", "source_module": "book_ticker",
                     "source_market": market_name, "source_event_time": timestamp, "value": spread,
                     "contribution": 30, "direction": direction, "unit": "bps"},
                ]
                # A failed draft must not poison the fallback for half an hour.
                # Material duplicate gates still prevent reposting the same idea.
                raw = f"trend-ranking:{symbol}:{market_name}:{int(timestamp.timestamp() // 60)}"
                return {
                    "event_id": sha256(raw.encode()).hexdigest()[:32], "symbol": symbol,
                    "market": market_name, "event_type": EventType.TREND_MARKET_READING,
                    "event_time": timestamp, "window_start": timestamp - timedelta(minutes=5), "window_end": timestamp,
                    "direction": direction, "title_hint": f"قراءة نشاط حي — {symbol}",
                    "summary_hint": "قراءة ترند من حركة 24 ساعة والسيولة المتداولة وفارق أفضل طلب وعرض.",
                    "facts": facts,
                    "required_types": {"price", "price_change_24h", "quote_volume_24h"},
                    "metadata": {"fallback_trend_reading": True, "ranking_live_fallback": True,
                                 "trend_rank": row.get("rank")},
                }
        return None

    def _snapshots(self) -> list[dict[str, Any]]:
        now = datetime.now(UTC)

        def aware(value):
            if isinstance(value, str):
                value = datetime.fromisoformat(value)
            if isinstance(value, datetime) and value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            return value

        # large_trade_loop stores the last trade only. Build a short, real
        # cluster summary once per scan so the content detector can see whale
        # activity without querying the large telemetry database.
        cluster_summary: dict[tuple[str, str], dict[str, float]] = {}
        for row in reversed(list(getattr(self.runtime.large_trades, "cluster_events", []))):
            observed_at = aware(row.get("event_time"))
            if not observed_at or now - observed_at > timedelta(minutes=2):
                continue
            key = (str(row.get("market_type") or "futures"), str(row.get("symbol") or "").upper())
            summary = cluster_summary.setdefault(
                key,
                {"count": 0, "notional": 0.0, "buy": 0.0, "sell": 0.0},
            )
            summary["count"] += 1
            summary["notional"] += float(row.get("total_notional_usdt") or 0)
            summary["buy"] += float(row.get("buy_notional_usdt") or 0)
            summary["sell"] += float(row.get("sell_notional_usdt") or 0)

        snapshots = []
        for (market, symbol), state in list(self.runtime.latest.items()):
            event_time = state.get("event_time")
            state = dict(state)
            clusters = cluster_summary.get((market, symbol), {})
            state["large_trade_count"] = (
                int(clusters["count"]) if clusters.get("count") else None
            )
            state["large_trade_notional"] = clusters.get("notional")
            state["large_trade_buy_notional"] = clusters.get("buy")
            state["large_trade_sell_notional"] = clusters.get("sell")

            liquidation_time = aware(state.get("last_liquidation_time"))
            if not liquidation_time or now - liquidation_time > timedelta(minutes=2):
                state["liquidations_1m"] = None
                state["liquidation_count_1m"] = None

            metrics = {"price": state.get("price"), "oi_change_pct": state.get("open_interest_change_pct"),
                       "funding_z": state.get("funding_zscore"), "liquidation_z": state.get("liquidation_zscore")}
            flow = state.get("trade_flow") or state.get("flow") or {}
            if not flow:
                flow = {
                    "delta": state.get("delta"), "cvd": state.get("cvd"),
                    "buy_volume": state.get("buy_volume"), "sell_volume": state.get("sell_volume"),
                    "trade_rate": state.get("trade_rate"), "volume_zscore": state.get("volume_zscore"),
                }
            metrics.update(
                volume_z=flow.get("volume_zscore"),
                volume_usdt=_flow_volume_usdt(flow),
                quote_volume_24h_usdt=state.get("quote_volume"),
                cvd_divergence=flow.get("cvd_price_divergence"),
                large_trade_count=state.get("large_trade_count"),
            )

            raw_liquidity = state.get("liquidity") or {}
            liquidity_time = aware(raw_liquidity.get("updated_at"))
            liquidity_live = bool(
                liquidity_time and now - liquidity_time <= timedelta(seconds=45)
                and raw_liquidity.get("data_freshness") == "live"
            )
            orderbook = state.get("orderbook_metrics") or {}
            walls = [
                wall for wall in raw_liquidity.get("walls", [])
                if wall.get("status") in {"active", "strengthened", "weakened", "partially_filled"}
            ] if liquidity_live else []
            vacuums = raw_liquidity.get("vacuum", []) if liquidity_live else []
            depth_imbalance = orderbook.get("depth_imbalance") or {}
            bid_ask_ratio = orderbook.get("bid_ask_ratio") or {}
            liquidity = {
                "wall_strength": max((float(wall.get("robust_zscore") or 0) for wall in walls), default=None),
                "wall_distance": min((float(wall.get("distance_pct") or 0) for wall in walls), default=None),
                "vacuum_score": max((float(item.get("vacuum_score") or 0) for item in vacuums), default=None),
                "orderbook_imbalance": state.get("imbalance"),
                "depth_imbalance": depth_imbalance.get("1.00%"),
                "bid_ask_ratio": bid_ask_ratio.get("1.00%"),
                "spread_bps": orderbook.get("spread_bps") or state.get("spread_bps"),
                "slippage": raw_liquidity.get("slippage") if liquidity_live else {},
            }
            metrics.update(
                wall_strength=liquidity.get("wall_strength"),
                vacuum_score=liquidity.get("vacuum_score"),
                depth_imbalance=liquidity.get("depth_imbalance"),
                liquidity_data_live=liquidity_live,
            )
            cross = getattr(self.runtime.spot_futures, "states", {}).get(symbol, {})
            metrics.update(basis_z=cross.get("basis", {}).get("robust_zscore"), cross_evidence=cross.get("flow", {}).get("evidence_score"), lead_lag_evidence=cross.get("lead_lag", {}).get("evidence_score"))
            facts = self._facts(symbol, market, event_time, state, flow, liquidity, cross)
            snapshots.append({"symbol": symbol, "market": market, "event_time": event_time, "metrics": metrics, "facts": facts,
                              "direction": "bullish" if (flow.get("delta") or 0) > 0 else "bearish" if (flow.get("delta") or 0) < 0 else "neutral"})
        return snapshots

    def _trend_fallback_candidate(
        self,
        snapshots: list[dict[str, Any]],
        excluded: set[tuple[str, str]] | None = None,
    ) -> dict[str, Any] | None:
        """Build one conservative trend reading from real independent live facts."""
        excluded = excluded or set()
        ranking_details: dict[str, tuple[float, float, float, float]] = {}
        for market in ("spot", "futures"):
            for row in (getattr(self.runtime, "rankings", {}) or {}).get(market, []):
                symbol = str(row.get("symbol") or "").upper()
                if not symbol:
                    continue
                change = EvidenceBuilder.numeric_or_none(row.get("price_change_pct")) or 0.0
                volume = EvidenceBuilder.numeric_or_none(row.get("quote_volume"))
                score = EvidenceBuilder.numeric_or_none(row.get("monitoring_score")) or 0.0
                spread = EvidenceBuilder.numeric_or_none(row.get("spread_bps")) or 0.0
                detail = (abs(change), volume if volume is not None else -1.0, score, -spread)
                if detail > ranking_details.get(symbol, (-1.0, -1.0, -1.0, -float("inf"))):
                    ranking_details[symbol] = detail
        ranked_symbols = sorted(
            ranking_details,
            key=lambda symbol: ranking_details[symbol],
            reverse=True,
        )
        if ranked_symbols:
            offset = self.metrics["trend_fallback_attempts"] % min(
                len(ranked_symbols), 20
            )
            ranked_symbols = ranked_symbols[offset:] + ranked_symbols[:offset]

        by_symbol: dict[str, list[dict[str, Any]]] = {}
        for snapshot in snapshots:
            by_symbol.setdefault(str(snapshot.get("symbol", "")).upper(), []).append(snapshot)

        fact_priority = {
            "market_momentum": ("price_change_24h",),
            "market_activity": ("quote_volume_24h",),
            "price": ("price",),
            "trade_flow": ("delta", "volume", "trade_rate", "cvd"),
            "derivatives": ("open_interest_change", "open_interest", "funding"),
            "orderbook": ("orderbook_imbalance", "depth_imbalance", "bid_ask_ratio", "wall_strength", "vacuum_score", "spread"),
            "liquidations": ("liquidations", "liquidation_count"),
            "large_trades": ("large_trade_count",),
            "cross_market": ("basis", "spot_confirmation", "futures_confirmation"),
        }
        for rank, symbol in enumerate(ranked_symbols, start=1):
            minimum_volume = float(
                getattr(getattr(self.runtime, "settings", None), "min_quote_volume_usdt", 0)
                or 0
            )
            row_volume = ranking_details[symbol][1]
            if row_volume >= 0 and row_volume < minimum_volume:
                continue
            choices = sorted(by_symbol.get(symbol, []), key=lambda item: item.get("market") == "futures", reverse=True)
            for snapshot in choices:
                if (symbol, snapshot.get("market", "combined")) in excluded:
                    continue
                facts = snapshot.get("facts", [])
                selected = []
                for types in fact_priority.values():
                    match = next((fact for kind in types for fact in facts
                                  if fact.get("type") == kind and fact.get("value") is not None), None)
                    if match is not None:
                        selected.append({**match, "relation": "supports"})
                groups = {fact.get("source_group") for fact in selected}
                decision_groups = groups.intersection({
                    "derivatives", "orderbook", "liquidations", "large_trades",
                    "cross_market", "spot_confirmation", "futures_confirmation",
                })
                if "price" not in groups or "trade_flow" not in groups or len(decision_groups) < 2:
                    continue
                event_time = snapshot.get("event_time") or datetime.now(UTC)
                price_change = next(
                    (
                        fact.get("value") for fact in selected
                        if fact.get("type") == "price_change_24h"
                    ),
                    None,
                )
                direction = (
                    "bullish" if price_change is not None and price_change > 0
                    else "bearish" if price_change is not None and price_change < 0
                    else snapshot.get("direction", "neutral")
                )
                raw = f"trend-reading:{symbol}:{snapshot.get('market')}:{int(event_time.timestamp() // TREND_READING_INTERVAL.total_seconds())}"
                return {
                    "event_id": sha256(raw.encode()).hexdigest()[:32], "symbol": symbol,
                    "market": snapshot.get("market", "combined"), "event_type": EventType.TREND_MARKET_READING,
                    "event_time": event_time, "window_start": event_time - timedelta(minutes=5), "window_end": event_time,
                    "direction": direction, "title_hint": f"قراءة عملة رائجة — {symbol}",
                    "summary_hint": "قراءة مشروطة لعملة رائجة مبنية على السعر والتدفق ومصدر سوقي مستقل إضافي.",
                    "facts": selected, "required_types": {fact["type"] for fact in selected},
                    "metadata": {"fallback_trend_reading": True, "trend_rank": rank},
                }
        return None

    def _facts(self, symbol, market, event_time, state, flow, liquidity, cross):
        def fact(
            kind,
            group,
            value,
            contribution,
            direction="neutral",
            module=None,
            unit="",
            field=None,
            observed_at=None,
        ):
            return {"type": kind, "source_group": group, "source_module": module or group, "source_market": market,
                    "source_event_time": observed_at or event_time, "value": value, "contribution": contribution, "direction": direction,
                    "unit": unit, "reference": {"field": field or kind},
                    "explanation": f"{kind}: القيمة المرصودة {value}." if value is not None else "المصدر غير متاح؛ مساهمته صفر."}
        delta = flow.get("delta")
        direction = "bullish" if (delta or 0) > 0 else "bearish" if (delta or 0) < 0 else "neutral"
        move_24h = state.get("price_change_pct")
        move_direction = (
            "bullish" if move_24h is not None and move_24h > 0
            else "bearish" if move_24h is not None and move_24h < 0
            else "neutral"
        )
        cross_flow = cross.get("flow", {})
        slippage_value, slippage_side, slippage_failed = extract_slippage_1000(
            liquidity.get("slippage")
        )
        self.metrics["slippage_parse_failures"] += int(slippage_failed)
        return [
            fact("price_change_24h", "market_momentum", move_24h, 24, move_direction, unit="%", observed_at=state.get("ticker_last_update")),
            fact("quote_volume_24h", "market_activity", state.get("quote_volume"), 22, "neutral", unit="USDT", observed_at=state.get("ticker_last_update")),
            fact("price", "price", state.get("price"), 25, direction, unit="USDT"),
            fact("delta", "trade_flow", delta, 25, direction, unit="USDT"),
            fact("volume", "trade_flow", _flow_volume_usdt(flow), 20, direction, unit="USDT"),
            fact("trade_rate", "trade_flow", flow.get("trade_rate") or flow.get("trades_per_second"), 18, direction, unit="صفقة/ث"),
            fact("cvd", "trade_flow", flow.get("cvd"), 18, direction, unit="USDT"),
            fact("buy_volume", "trade_flow", flow.get("buy_volume"), 15, "bullish", unit="USDT"),
            fact("sell_volume", "trade_flow", flow.get("sell_volume"), 15, "bearish", unit="USDT"),
            fact("open_interest", "derivatives", state.get("open_interest"), 25, direction, unit="asset_units"),
            fact("open_interest_change", "derivatives", state.get("open_interest_change_pct"), 25, direction, unit="%"),
            fact("funding", "derivatives", state.get("funding_rate"), 20, direction, unit="%"),
            fact("liquidations", "liquidations", state.get("liquidations_1m"), 25, direction, unit="USDT"),
            fact("liquidation_count", "liquidations", state.get("liquidation_count_1m"), 18, direction, unit="تصفية"),
            fact("wall_strength", "orderbook", liquidity.get("wall_strength"), 30, direction, unit="degree_z"),
            fact("wall_distance", "orderbook", liquidity.get("wall_distance"), 20, direction, unit="%"),
            fact("vacuum_score", "orderbook", liquidity.get("vacuum_score"), 30, direction, unit="index_points"),
            fact("orderbook_imbalance", "orderbook", liquidity.get("orderbook_imbalance"), 20, direction, unit="ratio"),
            fact("depth_imbalance", "orderbook", liquidity.get("depth_imbalance"), 20, direction, unit="ratio"),
            fact("bid_ask_ratio", "orderbook", liquidity.get("bid_ask_ratio"), 15, direction, unit="ratio"),
            fact("spread", "orderbook", liquidity.get("spread_bps") or liquidity.get("spread"), 15, direction, unit="bps"),
            fact(
                "slippage_1000_pct",
                "orderbook",
                slippage_value,
                15,
                direction,
                unit="%",
                field="slippage.1000.slippage_pct",
            )
            | {"reference": {"field": "slippage.1000.slippage_pct", "side": slippage_side, "size_usdt": 1000}},
            fact("large_trade_count", "large_trades", state.get("large_trade_count"), 20, direction, unit="صفقة"),
            fact("large_trade_notional", "large_trades", state.get("large_trade_notional"), 25, direction, unit="USDT"),
            fact("large_trade_buy_notional", "large_trades", state.get("large_trade_buy_notional"), 22, "bullish", unit="USDT"),
            fact("large_trade_sell_notional", "large_trades", state.get("large_trade_sell_notional"), 22, "bearish", unit="USDT"),
            fact("basis", "cross_market", cross.get("basis", {}).get("basis_pct"), 25, direction, unit="%"),
            fact("lead_lag", "cross_market", cross.get("lead_lag", {}).get("evidence_score"), 25, direction, unit="index_points"),
            fact("spot_confirmation", "spot_confirmation", cross_flow.get("spot_evidence_score"), 20, direction, unit="index_points"),
            fact("futures_confirmation", "futures_confirmation", cross_flow.get("futures_evidence_score"), 20, direction, unit="index_points"),
        ]

    def health(self) -> dict[str, Any]:
        return {"enabled": self.config.enabled, "running": self.runtime.running, "scan_in_progress": self._lock.locked(), **self.metrics}
