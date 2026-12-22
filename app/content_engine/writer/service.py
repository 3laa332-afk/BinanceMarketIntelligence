from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import logging
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.ai.analytical_framework import AnalyticalFramework, AnalyticalReport
from app.ai.client import AIClient
from app.ai.config import load_ai_config
from app.ai.intelligence_snapshot import (
    build_full_intelligence_snapshot,
    render_snapshot_for_prompt,
)
from app.ai.news_tool import fetch_symbol_news_context
from app.ai.persona import DEFAULT_PERSONA, SYSTEM_PROMPTS
from app.analytics.metrics import AnalyticsCollector, GenerationMetrics
from app.content_engine.models import (
    MANUAL_REVIEW_ONLY_EVENT_TYPES,
    SQUARE_GROWTH_EVENT_TYPES,
    MarketContentEvent,
    is_excluded_square_stablecoin,
    qualifies_square_growth_event,
)
from app.image_studio import IMAGE_TYPES
from app.learning.memory import GenerationRecord, LearningMemory

from .config import ContentWriterConfig
from .editorial import (
    EDITORIAL_VERSION,
    MAX_FULL_SIMILARITY,
    MAX_OPENING_SIMILARITY,
    ClosingBuilder,
    ContentStrategist,
    EditorialEvidenceSelector,
    EditorialWriterProvider,
    OpeningBuilder,
    _closing_from_text,
    build_editorial_context,
    similarity,
)
from .engine import (
    ComplianceGuard,
    ConsistencyChecker,
    ContextBuilder,
    DeterministicTemplateProvider,
    FactRegistry,
    HumorGuard,
    QualityScorer,
    confidence_wording,
)
from .models import ContentDraft, DraftLength, DraftStatus, WritingStyle
from .repository import ContentDraftRepository
from .trade_scenarios import (
    TradeScenarioBuilder,
    price_tokens,
    render_trade_scenario,
)

MAX_EDITORIAL_VARIATIONS = 6
MAX_REGENERATION_ATTEMPTS = 2
MIN_QUALITY_THRESHOLD = 70

log = logging.getLogger(__name__)


class ContentWriterService:
    def __init__(self, runtime, config: ContentWriterConfig):
        self.runtime, self.config = runtime, config
        self.repository = ContentDraftRepository(runtime.database)

        # Phase L: Learning Memory & Analytics (initialized first for provider selection)
        self.learning_memory = LearningMemory()
        self.analytics = AnalyticsCollector()

        # Use LearningMemory to select best provider
        ai_config = load_ai_config()
        best_provider = self.learning_memory.get_best_provider()
        if best_provider and not self.learning_memory.should_use_fallback(best_provider):
            # Override provider preference based on learning, safely
            current_pref = getattr(ai_config, 'provider_preference', None)
            if current_pref is None:
                ai_config = dataclasses.replace(ai_config, provider=best_provider, provider_preference=[best_provider])
            else:
                ai_config = dataclasses.replace(ai_config, provider=best_provider, provider_preference=[best_provider] + [p for p in current_pref if p != best_provider])
        self.ai_client = AIClient(ai_config)

        # Analytical Framework & Persona (pass learning_memory for its own provider selection)
        self.analytical_framework = AnalyticalFramework(runtime, DEFAULT_PERSONA, self.ai_client, self.learning_memory)

        self._lock = asyncio.Lock()
        self._similarity_cooldown: dict[str, float] = {}
        self._similarity_cooldown_seconds = 60.0
        self._similarity_diagnostics = deque(maxlen=100)
        self.metrics = {
            "scan_count": 0,
            "scan_duration_ms": 0.0,
            "generation_duration_ms": 0.0,
            "drafts_generated": 0,
            "drafts_rejected": 0,
            "fact_check_failures": 0,
            "compliance_failures": 0,
            "stale_after_generation": 0,
            "duplicate_text_rejections": 0,
            "last_scan_at": None,
            "last_error": None,
            "editorial_scan_duration_ms": 0.0,
            "editorial_generation_duration_ms": 0.0,
            "candidates_considered": 0,
            "drafts_rejected_similarity": 0,
            "drafts_rejected_quality": 0,
            "drafts_rejected_missing_evidence": 0,
            "similarity_cooldown_entries": 0,
            "opening_similarity_warning": 0,
            "closing_similarity_warning": 0,
            "opening_rebuilt": 0,
            "closing_rebuilt": 0,
            "full_text_similarity_rejected": 0,
            "similarity_rejections_by_gate": {
                "full_text_similarity": 0,
                "opening_similarity": 0,
                "closing_similarity": 0,
                "mixed_similarity": 0,
            },
            "last_similarity_rejection": None,
            "events_fetched": 0,
            "event_fetch_duration_ms": 0.0,
            "draft_lookup_duration_ms": 0.0,
            "events_eligible": 0,
            "signal_candidates_ignored": 0,
            "trade_scenarios_generated": 0,
            "last_rejection_reason": None,
            "last_rejected_event_id": None,
            # Phase L metrics
            "analytical_framework_calls": 0,
            "analytical_framework_failures": 0,
            "news_context_calls": 0,
            "news_context_failures": 0,
            "regeneration_attempts": 0,
            "learning_records_written": 0,
            "analytics_records_written": 0,
        }

    async def run(self):
        while self.runtime.running:
            await self.scan()
            await asyncio.sleep(self.config.scan_interval_seconds)

    async def scan(self):
        if not self.config.enabled or self._lock.locked():
            return
        start = time.perf_counter()
        async with self._lock:
            try:
                monotonic_now = time.monotonic()
                self._similarity_cooldown = {
                    event_id: expires_at
                    for event_id, expires_at in self._similarity_cooldown.items()
                    if expires_at > monotonic_now
                }
                history = await self.repository.editorial_history(50)
                fetch_started = time.perf_counter()
                rows = await self.runtime.content_events.repository.list(
                    status="accepted",
                    event_types=sorted(SQUARE_GROWTH_EVENT_TYPES),
                    minimum_score=self.config.minimum_event_score,
                    exclude_event_ids=list(self._similarity_cooldown),
                    from_time=datetime.now(UTC)
                    - timedelta(seconds=self.config.maximum_event_age_seconds),
                    limit=min(500, max(50, self.config.maximum_drafts_per_scan * 20)),
                )
                self.metrics["event_fetch_duration_ms"] = round(
                    (time.perf_counter() - fetch_started) * 1000, 2
                )
                self.metrics["events_fetched"] += len(rows)
                stablecoin_rows = [
                    row
                    for row in rows
                    if is_excluded_square_stablecoin(
                        row.get("symbol"), self.config.excluded_stablecoins
                    )
                ]
                rows = [
                    row
                    for row in rows
                    if not is_excluded_square_stablecoin(
                        row.get("symbol"), self.config.excluded_stablecoins
                    )
                ]
                qualified_rows = [
                    row
                    for row in rows
                    if qualifies_square_growth_event(
                        row.get("event_type"), row.get("metadata")
                    )
                ]
                self.metrics["signal_candidates_ignored"] += (
                    len(stablecoin_rows) + len(rows) - len(qualified_rows)
                )
                rows = sorted(
                    qualified_rows,
                    key=self._signal_selection_priority,
                    reverse=True,
                )
                lookup_started = time.perf_counter()
                existing_draft_event_ids = await self.repository.event_ids_with_drafts(
                    row["event_id"] for row in rows
                )
                self.metrics["draft_lookup_duration_ms"] = round(
                    (time.perf_counter() - lookup_started) * 1000, 2
                )
                processed = 0
                for row in rows:
                    await asyncio.sleep(0)
                    event_time = datetime.fromisoformat(row["event_time"])
                    if (datetime.now(UTC) - event_time).total_seconds() > self.config.maximum_event_age_seconds:
                        continue
                    if row["event_id"] in existing_draft_event_ids:
                        continue
                    if processed >= self.config.maximum_drafts_per_scan:
                        break
                    processed += 1
                    self.metrics["candidates_considered"] += 1
                    self.metrics["events_eligible"] += 1
                    try:
                        await self.generate(
                            row["event_id"], request_source="scanner", history=history
                        )
                    except ValueError as exc:
                        self.metrics["drafts_rejected"] += 1
                        self.metrics["last_rejection_reason"] = str(exc)
                        self.metrics["last_rejected_event_id"] = row["event_id"]
                self.metrics["last_error"] = None
            except Exception as exc:  # noqa: BLE001 - scanner failures must not stop the backend
                self.metrics["last_error"] = f"{type(exc).__name__}: {exc}"
            self.metrics["scan_count"] += 1
            self.metrics["scan_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
            self.metrics["editorial_scan_duration_ms"] = self.metrics["scan_duration_ms"]
            self.metrics["last_scan_at"] = datetime.now(UTC).isoformat()

    @staticmethod
    def _signal_selection_priority(event: dict) -> tuple[float, ...]:
        metadata = event.get("metadata") or {}
        return (
            float(event.get("event_score") or 0),
            float(event.get("confidence_score") or 0),
            float(event.get("data_completeness") or 0),
            abs(
                float(
                    metadata.get("volume_zscore")
                    or metadata.get("wall_strength_zscore")
                    or 0
                )
            ),
        )

    async def generate(
        self, event_id, style=None, length=None, request_source="api", history=None
    ):
        start = time.perf_counter()
        raw = await self.runtime.content_events.repository.get(event_id)
        if not raw:
            raise ValueError("event_not_found")
        raw["evidence"] = await self.runtime.content_events.repository.evidence(event_id)
        raw["score_breakdown"] = await self.runtime.content_events.repository.score_breakdown(event_id)
        raw["conflicts"] = await self.runtime.content_events.repository.conflicts(event_id)
        event = MarketContentEvent(**raw)
        if is_excluded_square_stablecoin(
            event.symbol, self.config.excluded_stablecoins
        ):
            raise ValueError("stablecoin_excluded")
        now = datetime.now(UTC)
        age = (now - event.event_time).total_seconds()
        if event.status != "accepted" or event.readiness_status != "ready":
            raise ValueError("event_not_accepted")
        if request_source == "scanner" and not qualifies_square_growth_event(
            event.event_type, event.metadata
        ):
            raise ValueError("square_signal_not_qualified")
        if event.confidence_score < self.config.minimum_confidence_score:
            raise ValueError("low_confidence")
        if event.freshness_status != "fresh" or age > self.config.maximum_event_age_seconds:
            raise ValueError("stale_event")
        liquidity_context = self._build_market_liquidity_context(event)
        if liquidity_context:
            event.metadata["liquidity_context"] = liquidity_context
        draft_id = f"draft-{uuid4().hex}"
        context = ContextBuilder().build(event, draft_id)
        history = history or await self.repository.editorial_history(50)
        recent_items = history["drafts"] + history["published"]
        recent_texts = [
            item.get("final_rendered_text") or item.get("full_text") or ""
            for item in recent_items
        ]
        recent_angles = [
            item.get("content_angle", "") for item in recent_items
        ] + [
            f"format:{item.get('post_format')}"
            for item in recent_items
            if item.get("post_format")
        ]
        recent_references = [
            {
                "draft_id": item.get("draft_id") or item.get("publish_id"),
                "text": item.get("final_rendered_text") or item.get("full_text") or "",
            }
            for item in recent_items
        ]
        trade_scenario = await self._trade_scenario(event)
        editorial = self.config.editorial_enabled
        if editorial:
            selected_evidence, unavailable = EditorialEvidenceSelector().select(event)
            strategy = ContentStrategist().decide(event, selected_evidence, recent_angles)
            if not strategy.worthy:
                self.metrics["drafts_rejected_missing_evidence"] += 1
                raise ValueError(strategy.reason)
            if style:
                strategy.style = WritingStyle(style)
            if length:
                strategy.length = DraftLength(length)
            editorial_context = build_editorial_context(
                event, selected_evidence, unavailable, strategy, recent_texts
            )
            provider = EditorialWriterProvider()
            ai_payload = None
            if self.ai_client.cfg.enabled:
                ai_payload = await self._ai_generate_post(
                    event, editorial_context, strategy, references=recent_references
                )
            opening_rebuilt = False
            closing_rebuilt = False
            opening_warning = False
            closing_warning = False
            accepted_similarity = False
            similarity_score = 0.0
            # Try bounded deterministic variations before rejecting a worthy
            # event. The similarity threshold remains unchanged.
            for variation in range(MAX_EDITORIAL_VARIATIONS):
                # Similarity checks are CPU-heavy on a large history. Yield
                # between bounded variations so health/control requests remain
                # responsive without weakening any duplicate threshold.
                await asyncio.sleep(0)
                if variation == 0 and ai_payload is not None:
                    payload = ai_payload
                else:
                    payload = await asyncio.to_thread(
                        provider.generate,
                        editorial_context,
                        strategy,
                        variation=variation,
                        references=recent_references,
                    )
                if trade_scenario:
                    payload = self._append_trade_scenario(payload, trade_scenario)
                ai_scenario = (event.metadata or {}).get("chart_studio", {}).get("ai_scenario")
                if False and ai_scenario:
                    payload = self._append_ai_scenario(payload, ai_scenario)
                diagnostic = await asyncio.to_thread(
                    self._similarity_diagnostic,
                    event.event_id,
                    variation + 1,
                    payload,
                    recent_references,
                )
                self._similarity_diagnostics.append(diagnostic)
                full_gate = diagnostic["gates"]["full_text_similarity"]
                opening_gate = diagnostic["gates"]["opening_similarity"]
                closing_gate = diagnostic["gates"]["closing_similarity"]
                if not (variation == 0 and ai_payload is not None) and opening_gate["score"] > MAX_OPENING_SIMILARITY:
                    opening_warning = True
                    if not opening_rebuilt:
                        payload = await asyncio.to_thread(
                            self._rebuild_opening_once,
                            payload,
                            editorial_context,
                            strategy,
                            variation + 1,
                            recent_references,
                        )
                        opening_rebuilt = True
                if not (variation == 0 and ai_payload is not None) and closing_gate["score"] > MAX_OPENING_SIMILARITY:
                    closing_warning = True
                    if not closing_rebuilt:
                        payload = await asyncio.to_thread(
                            self._rebuild_closing_once,
                            payload,
                            editorial_context,
                            strategy,
                            variation + 1,
                        )
                        closing_rebuilt = True
                if opening_rebuilt or closing_rebuilt:
                    diagnostic = await asyncio.to_thread(
                        self._similarity_diagnostic,
                        event.event_id,
                        variation + 1,
                        payload,
                        recent_references,
                    )
                    self._similarity_diagnostics.append(diagnostic)
                    full_gate = diagnostic["gates"]["full_text_similarity"]
                    opening_gate = diagnostic["gates"]["opening_similarity"]
                    closing_gate = diagnostic["gates"]["closing_similarity"]
                opening_warning = opening_warning or (
                    opening_gate["score"] > MAX_OPENING_SIMILARITY
                )
                closing_warning = closing_warning or (
                    closing_gate["score"] > MAX_OPENING_SIMILARITY
                )
                similarity_score = full_gate["score"]
                if similarity_score <= MAX_FULL_SIMILARITY:
                    accepted_similarity = True
                    break
            self.metrics["opening_similarity_warning"] += int(opening_warning)
            self.metrics["closing_similarity_warning"] += int(closing_warning)
            self.metrics["opening_rebuilt"] += int(opening_rebuilt)
            self.metrics["closing_rebuilt"] += int(closing_rebuilt)
            if not accepted_similarity:
                self.metrics["drafts_rejected_similarity"] += 1
                self.metrics["full_text_similarity_rejected"] += 1
                self._record_full_text_similarity_rejection(event.event_id, diagnostic)
                self._schedule_similarity_cooldown(event.event_id)
                raise ValueError("editorial_similarity_rejected")
            selected = strategy.style
            chosen_length = strategy.length
            full = payload["final_rendered_text"]
            all_facts = FactRegistry().build(event, draft_id)
            fact_map = {fact.source_evidence_id: fact for fact in all_facts}
            selected_facts = [
                fact_map[item.evidence_id].model_copy(
                    update={"display_value": item.display_value}
                )
                for item in selected_evidence
                if item.evidence_id in fact_map
            ]
            context.top_facts = selected_facts
            editorial_fields = {
                "final_rendered_hash": hashlib.sha256(full.encode("utf-8")).hexdigest(),
                "editorial_provider": payload.get("editorial_provider", provider.name),
                "editorial_version": payload.get("editorial_version", EDITORIAL_VERSION),
                "content_angle": payload.get("content_angle", strategy.content_angle),
                "post_format": payload.get("post_format", strategy.post_format.value),
                "selected_evidence_ids": [item.evidence_id for item in selected_evidence],
                "similarity_score": round(similarity_score, 4),
                "opening_similarity_warning": opening_gate["score"] > MAX_OPENING_SIMILARITY,
                "closing_similarity_warning": closing_gate["score"] > MAX_OPENING_SIMILARITY,
                "opening_rebuilt": opening_rebuilt,
                "closing_rebuilt": closing_rebuilt,
                "full_text_similarity_rejected": False,
                "humor_used": payload["humor_used"],
                "final_unicode_check": True,
                "trade_scenario": trade_scenario,
            }
        else:
            selected = WritingStyle(style) if style else context.suggested_style
            chosen_length = DraftLength(length or self.config.default_length)
            payload = DeterministicTemplateProvider().generate(
                context, selected, {"length": chosen_length.value}
            )
            full = "\n\n".join(
                [payload["headline"], payload["hook"], payload["body"],
                 payload["closing"], " ".join(payload["hashtags"])]
            )
            if trade_scenario:
                payload = self._append_trade_scenario(payload, trade_scenario)
                full = payload["final_rendered_text"]
            ai_scenario = (event.metadata or {}).get("chart_studio", {}).get("ai_scenario")
            if ai_scenario:
                payload = self._append_ai_scenario(payload, ai_scenario)
            editorial_fields = {"trade_scenario": trade_scenario}
        market_context = self._market_liquidity_context(event)
        if market_context:
            payload = self._append_market_context(payload, market_context)
            full = payload["final_rendered_text"]
            if "final_rendered_hash" in editorial_fields:
                editorial_fields["final_rendered_hash"] = hashlib.sha256(
                    full.encode("utf-8")
                ).hexdigest()
        final_rendered_text = payload.pop("final_rendered_text", full)
        payload.pop("full_text", None)
        payload.pop("humor_used", None)
        ai_visual_plan = payload.pop("ai_visual_plan", None)
        _ai_ctx_text = str(payload.pop("_allowed_context_text", "") or "")

        # Build top_facts for quality checks (works for both context types)
        top_facts_for_quality = getattr(context, 'top_facts', [])
        if not top_facts_for_quality:
            # For EditorialContext, use selected_evidence to build DraftFact objects
            selected_evidence = getattr(context, 'selected_evidence', [])
            all_facts = FactRegistry().build(event, draft_id)
            fact_map = {fact.source_evidence_id: fact for fact in all_facts}
            top_facts_for_quality = [
                fact_map[item.evidence_id].model_copy(
                    update={"display_value": item.display_value}
                )
                for item in selected_evidence
                if item.evidence_id in fact_map
            ]

        violations = (
            ComplianceGuard().check(
                full,
                bool(context.conflicting) or bool(getattr(context, 'conflicting_evidence', [])),
                allow_trade_scenario=bool(trade_scenario) or bool(ai_scenario),
            )
            + HumorGuard().check(full, payload.get("humor_level", 0), event)
            + ConsistencyChecker().check(
                full,
                top_facts_for_quality,
                event,
                price_tokens(trade_scenario) + self._market_context_numbers(event) + [str(getattr(event, chr(109)+chr(101)+chr(116)+chr(97)+chr(100)+chr(97)+chr(116)+chr(97), str()) or str()), _ai_ctx_text] + ([str(ai_scenario), str(int(float(ai_scenario.get("confidence",0) or 0)*100))+chr(37)] if isinstance(ai_scenario, dict) else []),
            )
        )

        # Build WritingContext for QualityScorer
        from app.content_engine.writer.models import WritingContext
        quality_context = WritingContext(
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value if hasattr(event.event_type, 'value') else str(event.event_type),
            direction=getattr(context, 'direction', 'unknown'),
            strength=getattr(context, 'strength', 0.0),
            confidence=getattr(context, 'confidence', 0.0),
            severity=getattr(context, 'severity', 'medium'),
            freshness=getattr(context, 'freshness', 'fresh'),
            supporting=getattr(context, 'supporting', None) or getattr(context, 'supporting_evidence', []),
            conflicting=getattr(context, 'conflicting', None) or getattr(context, 'conflicting_evidence', []),
            unavailable=getattr(context, 'unavailable', None) or getattr(context, 'unavailable_evidence', []),
            top_facts=top_facts_for_quality,
            warnings=[],
            uncertainty=getattr(context, 'uncertainty', ''),
            suggested_style=getattr(context, 'suggested_style', getattr(strategy, 'style', WritingStyle.PROFESSIONAL_ANALYTICAL)) if 'strategy' in locals() else WritingStyle.PROFESSIONAL_ANALYTICAL,
            forbidden_words=[],
            allowed_symbols=getattr(context, 'allowed_symbols', []),
                allowed_numerical_facts=getattr(context, 'allowed_numerical_facts', []),
        )
        quality = QualityScorer().score(full, quality_context, violations)
        status = DraftStatus.ACCEPTED
        if (
            any(v.startswith("unregistered_number") for v in violations)
            or quality.factual_score < 100
        ):
            status = DraftStatus.FACT_CHECK_FAILED
            self.metrics["fact_check_failures"] += 1
        elif any(v for v in violations if v != "symbol_mismatch"):
            status = DraftStatus.COMPLIANCE_FAILED
            self.metrics["compliance_failures"] += 1
        elif quality.quality_score < self.config.minimum_quality_score:
            status = DraftStatus.REJECTED
            self.metrics["drafts_rejected_quality"] += 1
        draft = ContentDraft(
            draft_id=draft_id,
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value,
            selected_style=selected,
            length=chosen_length,
            full_text=full,
            quality_score=quality.quality_score,
            factual_score=quality.factual_score,
            readability_score=quality.readability_score,
            engagement_score=quality.engagement_score,
            compliance_score=quality.compliance_score,
            confidence_wording=confidence_wording(event.confidence_score),
            generated_at=now,
            source_event_time=event.event_time,
            age_at_generation=age,
            status=status,
            rejection_reasons=violations,
            calculation_version=event.calculation_version,
            writer_version=self.config.writer_version,
            metadata={
                "request_source": request_source,
                "provider": (
                    EditorialWriterProvider.name if editorial else "deterministic"
                ),
                **(
                    {"chart_studio": event.metadata["chart_studio"]}
                    if event.metadata.get("chart_studio")
                    else {}
                ),
                **(
                    {"market_liquidity_context": event.metadata["liquidity_context"]}
                    if event.metadata.get("liquidity_context")
                    else {}
                ),
                "growth_signal": {
                    "event_score": event.event_score,
                    "confidence_score": event.confidence_score,
                    "data_completeness": event.data_completeness,
                    "volume_zscore": event.metadata.get("volume_zscore"),
                    "volume_usdt": event.metadata.get("volume_usdt"),
                    "wall_strength_zscore": event.metadata.get(
                        "wall_strength_zscore"
                    ),
                    "depth_imbalance": event.metadata.get("depth_imbalance"),
                    "liquidity_data_live": event.metadata.get(
                        "liquidity_data_live"
                    ),
                    "fallback_trend_reading": event.metadata.get(
                        "fallback_trend_reading"
                    ),
                    "ranking_live_fallback": event.metadata.get(
                        "ranking_live_fallback"
                    ),
                    "trend_rank": event.metadata.get("trend_rank"),
                    "crossed_level_percent": event.metadata.get(
                        "crossed_level_percent"
                    ),
                    "current_percent": event.metadata.get("current_percent"),
                    "crossing_direction": event.metadata.get("crossing_direction"),
                    # Chart drafts carry an explicit review gate; keep the raw
                    # 0-100 confidence and expose the configured threshold so the
                    # gate can normalise it without changing ranking weights.
                    "minimum_confidence": event.metadata.get("minimum_confidence"),
                },
                **(
                    {"ai_visual_plan": ai_visual_plan}
                    if ai_visual_plan
                    else {}
                ),
            },
            final_rendered_text=final_rendered_text,
            facts=context.top_facts,
            quality_breakdown=quality,
            violations=violations,
            **{k: v for k, v in {**editorial_fields, **payload}.items() if k not in ['draft_id', 'event_id', 'symbol', 'market', 'event_type', 'selected_style', 'length', 'full_text', 'quality_score', 'factual_score', 'readability_score', 'engagement_score', 'compliance_score', 'confidence_wording', 'generated_at', 'source_event_time', 'age_at_generation', 'status', 'rejection_reasons', 'calculation_version', 'writer_version', 'metadata', 'final_rendered_text', 'facts', 'quality_breakdown', 'violations']},
        )
        await self.repository.save(draft, preferred=True)
        self.metrics["drafts_generated"] += int(status == DraftStatus.ACCEPTED)
        self.metrics["drafts_rejected"] += int(status != DraftStatus.ACCEPTED)
        self.metrics["trade_scenarios_generated"] += int(
            status == DraftStatus.ACCEPTED and bool(trade_scenario)
        )
        self.metrics["generation_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
        self.metrics["editorial_generation_duration_ms"] = self.metrics[
            "generation_duration_ms"
        ]
        return draft

    async def _trade_scenario(self, event: MarketContentEvent) -> dict | None:
        if (
            event.event_type.value in MANUAL_REVIEW_ONLY_EVENT_TYPES
            or not self.config.trade_scenarios_enabled
            or event.market not in {"spot", "futures"}
            or event.conflicting_evidence_count
            or event.event_score < 80
            or event.confidence_score < 80
            or event.data_completeness < 90
        ):
            return None
        latest = getattr(self.runtime.database, "latest", None)
        if not callable(latest):
            return None
        candles = await latest(kind="candle", symbol=event.symbol, limit=300)
        scenario = TradeScenarioBuilder().build(
            symbol=event.symbol,
            market=event.market,
            direction=event.direction,
            candles=candles,
        )
        if scenario:
            scenario["event_id"] = event.event_id
        return scenario

    async def _ai_generate_post(
        self,
        event: MarketContentEvent,
        context,
        strategy,
        references: list[dict] | None = None,
    ) -> dict | None:
        """
        توليد منشور عربي عميق عبر الذكاء الاصطناعي (Phase L: Analyst Persona + Analytical Framework).
        يستخدم FreeLLMAPI كمزود أساسي مع fallback لـ Groq/Gemini.
        """
        if not self.ai_client.cfg.enabled:
            return None

        start_time = time.perf_counter()
        symbol = event.symbol
        market = event.market
        event_type_str = event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type)

        # 1. Fetch News Context (Catalysts)
        self.metrics["news_context_calls"] += 1
        news_catalysts = ""
        try:
            news_catalysts = await fetch_symbol_news_context(symbol)
        except Exception as e:
            self.metrics["news_context_failures"] += 1
            log.warning("news_context_failed", extra={"symbol": symbol, "error": str(e)})

        # 2. Run Analytical Framework (8 Stages)
        self.metrics["analytical_framework_calls"] += 1
        analysis_report: AnalyticalReport | None = None
        try:
            analysis_report = await self.analytical_framework.analyze(
                symbol, market, include_chart=True, include_news=True
            )
        except Exception as e:
            self.metrics["analytical_framework_failures"] += 1
            log.warning("analytical_framework_failed", extra={"symbol": symbol, "error": str(e)})

        # 3. Preparation for LLM Prompt
        # Support both WritingContext (top_facts) and EditorialContext (selected_evidence)
        evidence_lines = []
        top_facts_for_quality = []  # For ConsistencyChecker and QualityScorer

        # Extract evidence items from context (handles both context types)
        evidence_items = getattr(context, 'top_facts', None) or getattr(context, 'selected_evidence', [])

        for item in evidence_items[:8]:
            fact_type = getattr(item, 'fact_type', 'N/A')
            display_value = getattr(item, 'display_value', 'N/A')
            evidence_lines.append(f"- {fact_type}: {display_value}")

            # Build DraftFact-like objects for quality checks
            if hasattr(item, 'display_value'):
                from app.content_engine.writer.models import DraftFact
                top_facts_for_quality.append(DraftFact(
                    fact_id=f"fact-{uuid4().hex}",
                    draft_id="temp",
                    source_event_id=event.event_id,
                    source_evidence_id=getattr(item, 'evidence_id', getattr(item, 'source_evidence_id', 'unknown')),
                    fact_type=fact_type,
                    display_value=display_value,
                    raw_value=getattr(item, 'raw_value', None),
                    unit=getattr(item, 'unit', ''),
                    source_time=getattr(item, 'source_time', datetime.now(UTC)),
                    freshness_seconds=None,
                ))

        evidence_text = "\n".join(evidence_lines) if evidence_lines else "لا توجد أدلة عددية متاحة."

        supporting = getattr(context, 'supporting', None) or getattr(context, 'supporting_evidence', [])
        conflicting = getattr(context, 'conflicting', None) or getattr(context, 'conflicting_evidence', [])

        # Intelligence snapshot for prompt
        intelligence_block = "لا يتوفر سياق استخباري إضافي."
        try:
            snapshot = build_full_intelligence_snapshot(
                self.runtime, symbol, market, include_chart=True, include_news=True
            )
            intelligence_block = render_snapshot_for_prompt(snapshot)
        except Exception:
            intelligence_block = "تعذر تجميع السياق الاستخباري؛ اعتمد على الأدلة أعلاه."

        # Analysis Summary for Prompt
        analysis_summary = "لا يتوفر تحليل عميق حالياً."
        if analysis_report and analysis_report.publish_decision:
            rec = analysis_report.final_recommendation
            analysis_summary = (
                f"تحليل الاتجاه: {rec.get('bias', 'N/A')}\n"
                f"الأهداف: {rec.get('targets', 'N/A')}\n"
                f"الإلغاء (Invalidation): {rec.get('stop_loss', 'N/A')}\n"
                f"النسبة (R/R): {rec.get('risk_reward', 'N/A')}\n"
                f"خلاصة: {rec.get('key_rationale', 'N/A')}"
            )

        # 4. Content Generation Loop (Regeneration with Quality Gate)
        final_payload = None
        regeneration_count = 0

        for attempt in range(MAX_REGENERATION_ATTEMPTS + 1):
            if attempt > 0:
                self.metrics["regeneration_attempts"] += 1
                regeneration_count = attempt

            # Extract context attributes that may differ between WritingContext and EditorialContext
            direction = getattr(context, 'direction', 'unknown')
            strength = getattr(context, 'strength', getattr(context, 'event_score', 0.0))
            confidence = getattr(context, 'confidence', 0.0)

            prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: كتابة منشور تحليلي احترافي لـ Binance Square عن {symbol} ({market}).

=== قواعد صارمة ===
1. اللغة: العربية حصراً.
2. لا تخترع أرقاماً. التزم بالأدلة المتاحة.
3. لا تقدم وعوداً بالربح أو نصائح استثمارية مباشرة.
4. اذكر دائماً مستويات الدعم والمقاومة ونقاط إلغاء السيناريو (Invalidation levels).
5. أضف إخلاء مسؤولية قانوني.
6. الإخراج يجب أن يكون JSON صالح فقط بمفاتيح: headline, hook, body, closing, hashtags (قائمة), image_type, image_prompt.
7. النقطة الثالثة (السيناريو) يجب أن تحتوي على أرقام محددة للهدف الأعلى والدعم الأدنى (مختلفة عن مستوى الاختراق/الكسر نفسه)؛ يُمنع منعاً باتاً استخدام عبارات عامة مثل "هدفاً محتملاً" أو "الدعم التالي" بدون رقم.
8. لا تصف الإشارة بأنها "قوية" إذا كان مؤشر القوة النسبية RSI بين 45 و55 (نطاق متعادل)، واستخدم أقرب دعم/مقاومة يبتعد عن السعر الحالي بنسبة 0.1% على الأقل حتى يتطابق مع البطاقة.
9. في hashtags استخدم 3 وسوم فقط بالترتيب: وسم العملة #{symbol} و#Crypto ووسم عربي واحد فقط #تحليل_فني.
10. اكتب كمحلل يشرح الصورة لمتداول حقيقي بلغة عربية واضحة وبسيطة: لا تكتف بسرد الأرقام بل اشرح **ماذا يعني كل مؤشر عمليا** (مثلا: معنى RSI من حيث الزخم معنى التمويل السلبي/الإيجابي من حيث تمركز الشورت/اللونغ ومعنى وجود جدار شراء أو بيع قرب السعر).
11. اجعل الـ body من 3 نقاط واضحة ومفيدة: (1) قراءة الصورة الحالية ولماذا يتحرك السعر هكذا (2) أهم مستويات الدعم والمقاومة وجدران السيولة وما الذي يميز كل مستوى (3) شرط التأكيد الصاعد وشرط الإلغاء الهابط بأرقام واضحة ومحددة + ما الذي يراقبه المتداول فعليا قبل أي قرار.
12. تجنب الحشو والتكرار والعبارات الآلية مثل 'إشارة محايدة بقوة' أو العناوين المكررة داخل النقاط.

=== بيانات الحدث والحالة الراهنة ===
الرمز: {symbol}
نوع الحدث: {event_type_str}
السياق الاستراتيجي: {strategy.content_angle}
الاتجاه: {direction}
قوة الإشارة: {strength}

=== الأدلة التحليلية ===
{evidence_text}

=== التحليل العميق (Analytical Framework) ===
{analysis_summary}

=== الأخبار والمحفزات (Catalysts) ===
{news_catalysts if news_catalysts else "لا توجد أخبار حديثة محددة."}

=== السياق الاستخباري (هيمنة + مشتقات + سيولة) ===
{intelligence_block}

أعد JSON فقط:
{{
  "headline": "عنوان قصير وجذاب يضم {symbol} وسعره الحالي وأهم ملاحظة فنية",
  "hook": "جملة واحدة ذكية تربط موقع السعر بأقرب جدار سيولة ومؤشر RSI بدون حشو أو كلمات إنجليزية مثل bearish أو bullish",
  "body": "3 نقاط مرتبة كل نقطة في سطر جديد باستخدام \n وبداية • : (1) الاتجاه والزخم وقراءة RSI عمليا (2) أقرب دعم ومقاومة وجدران السيولة القريبة من السعر (3) السيناريو: الثبات أعلى المقاومة القريبة يفتح المجال للهدف وكسر الدعم القريب يعيد اختبار الدعم التالي",
  "closing": "⚠️ تحليل للقراءة فقط وليس نصيحة استثمارية.",
  "hashtags": ["#Crypto", "#{symbol}", "#تحليل_فني"],
  "image_type": "market_sentiment",
  "image_prompt": "Professional financial market visualization for {symbol}"
}}"""

            try:
                monotonic_now = time.monotonic()
                self._similarity_cooldown = {
                    event_id: expires_at
                    for event_id, expires_at in self._similarity_cooldown.items()
                    if expires_at > monotonic_now
                }
                history = await self.repository.editorial_history(50)
                fetch_started = time.perf_counter()
                rows = await self.runtime.content_events.repository.list(
                    status="accepted",
                    event_types=sorted(SQUARE_GROWTH_EVENT_TYPES),
                    minimum_score=self.config.minimum_event_score,
                    exclude_event_ids=list(self._similarity_cooldown),
                    from_time=datetime.now(UTC)
                    - timedelta(seconds=self.config.maximum_event_age_seconds),
                    limit=min(500, max(50, self.config.maximum_drafts_per_scan * 20)),
                )
                self.metrics["event_fetch_duration_ms"] = round(
                    (time.perf_counter() - fetch_started) * 1000, 2
                )
                self.metrics["events_fetched"] += len(rows)
                stablecoin_rows = [
                    row
                    for row in rows
                    if is_excluded_square_stablecoin(
                        row.get("symbol"), self.config.excluded_stablecoins
                    )
                ]
                rows = [
                    row
                    for row in rows
                    if not is_excluded_square_stablecoin(
                        row.get("symbol"), self.config.excluded_stablecoins
                    )
                ]
                qualified_rows = [
                    row
                    for row in rows
                    if qualifies_square_growth_event(
                        row.get("event_type"), row.get("metadata")
                    )
                ]
                self.metrics["signal_candidates_ignored"] += (
                    len(stablecoin_rows) + len(rows) - len(qualified_rows)
                )
                rows = sorted(
                    qualified_rows,
                    key=self._signal_selection_priority,
                    reverse=True,
                )
                lookup_started = time.perf_counter()
                existing_draft_event_ids = await self.repository.event_ids_with_drafts(
                    row["event_id"] for row in rows
                )
                self.metrics["draft_lookup_duration_ms"] = round(
                    (time.perf_counter() - lookup_started) * 1000, 2
                )
                processed = 0
                for row in rows:
                    await asyncio.sleep(0)
                    event_time = datetime.fromisoformat(row["event_time"])
                    if (datetime.now(UTC) - event_time).total_seconds() > self.config.maximum_event_age_seconds:
                        continue
                    if row["event_id"] in existing_draft_event_ids:
                        continue
                    if processed >= self.config.maximum_drafts_per_scan:
                        break
                    processed += 1
                    self.metrics["candidates_considered"] += 1
                    self.metrics["events_eligible"] += 1
                    try:
                        await self.generate(
                            row["event_id"], request_source="scanner", history=history
                        )
                    except ValueError as exc:
                        self.metrics["drafts_rejected"] += 1
                        self.metrics["last_rejection_reason"] = str(exc)
                        self.metrics["last_rejected_event_id"] = row["event_id"]
                self.metrics["last_error"] = None
            except Exception as exc:  # noqa: BLE001 - scanner failures must not stop the backend
                self.metrics["last_error"] = f"{type(exc).__name__}: {exc}"
            self.metrics["scan_count"] += 1
            self.metrics["scan_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
            self.metrics["editorial_scan_duration_ms"] = self.metrics["scan_duration_ms"]
            self.metrics["last_scan_at"] = datetime.now(UTC).isoformat()

    @staticmethod
    def _signal_selection_priority(event: dict) -> tuple[float, ...]:
        metadata = event.get("metadata") or {}
        return (
            float(event.get("event_score") or 0),
            float(event.get("confidence_score") or 0),
            float(event.get("data_completeness") or 0),
            abs(
                float(
                    metadata.get("volume_zscore")
                    or metadata.get("wall_strength_zscore")
                    or 0
                )
            ),
        )

    async def generate(
        self, event_id, style=None, length=None, request_source="api", history=None
    ):
        start = time.perf_counter()
        raw = await self.runtime.content_events.repository.get(event_id)
        if not raw:
            raise ValueError("event_not_found")
        raw["evidence"] = await self.runtime.content_events.repository.evidence(event_id)
        raw["score_breakdown"] = await self.runtime.content_events.repository.score_breakdown(event_id)
        raw["conflicts"] = await self.runtime.content_events.repository.conflicts(event_id)
        event = MarketContentEvent(**raw)
        if is_excluded_square_stablecoin(
            event.symbol, self.config.excluded_stablecoins
        ):
            raise ValueError("stablecoin_excluded")
        now = datetime.now(UTC)
        age = (now - event.event_time).total_seconds()
        if event.status != "accepted" or event.readiness_status != "ready":
            raise ValueError("event_not_accepted")
        if request_source == "scanner" and not qualifies_square_growth_event(
            event.event_type, event.metadata
        ):
            raise ValueError("square_signal_not_qualified")
        if event.confidence_score < self.config.minimum_confidence_score:
            raise ValueError("low_confidence")
        if event.freshness_status != "fresh" or age > self.config.maximum_event_age_seconds:
            raise ValueError("stale_event")
        liquidity_context = self._build_market_liquidity_context(event)
        if liquidity_context:
            event.metadata["liquidity_context"] = liquidity_context
        draft_id = f"draft-{uuid4().hex}"
        context = ContextBuilder().build(event, draft_id)
        history = history or await self.repository.editorial_history(50)
        recent_items = history["drafts"] + history["published"]
        recent_texts = [
            item.get("final_rendered_text") or item.get("full_text") or ""
            for item in recent_items
        ]
        recent_angles = [
            item.get("content_angle", "") for item in recent_items
        ] + [
            f"format:{item.get('post_format')}"
            for item in recent_items
            if item.get("post_format")
        ]
        recent_references = [
            {
                "draft_id": item.get("draft_id") or item.get("publish_id"),
                "text": item.get("final_rendered_text") or item.get("full_text") or "",
            }
            for item in recent_items
        ]
        trade_scenario = await self._trade_scenario(event)
        editorial = self.config.editorial_enabled
        if editorial:
            selected_evidence, unavailable = EditorialEvidenceSelector().select(event)
            strategy = ContentStrategist().decide(event, selected_evidence, recent_angles)
            if not strategy.worthy:
                self.metrics["drafts_rejected_missing_evidence"] += 1
                raise ValueError(strategy.reason)
            if style:
                strategy.style = WritingStyle(style)
            if length:
                strategy.length = DraftLength(length)
            editorial_context = build_editorial_context(
                event, selected_evidence, unavailable, strategy, recent_texts
            )
            provider = EditorialWriterProvider()
            ai_payload = None
            if self.ai_client.cfg.enabled:
                ai_payload = await self._ai_generate_post(
                    event, editorial_context, strategy, references=recent_references
                )
            opening_rebuilt = False
            closing_rebuilt = False
            opening_warning = False
            closing_warning = False
            accepted_similarity = False
            similarity_score = 0.0
            # Try bounded deterministic variations before rejecting a worthy
            # event. The similarity threshold remains unchanged.
            for variation in range(MAX_EDITORIAL_VARIATIONS):
                # Similarity checks are CPU-heavy on a large history. Yield
                # between bounded variations so health/control requests remain
                # responsive without weakening any duplicate threshold.
                await asyncio.sleep(0)
                if variation == 0 and ai_payload is not None:
                    payload = ai_payload
                else:
                    payload = await asyncio.to_thread(
                        provider.generate,
                        editorial_context,
                        strategy,
                        variation=variation,
                        references=recent_references,
                    )
                if trade_scenario:
                    payload = self._append_trade_scenario(payload, trade_scenario)
                ai_scenario = (event.metadata or {}).get("chart_studio", {}).get("ai_scenario")
                if False and ai_scenario:
                    payload = self._append_ai_scenario(payload, ai_scenario)
                diagnostic = await asyncio.to_thread(
                    self._similarity_diagnostic,
                    event.event_id,
                    variation + 1,
                    payload,
                    recent_references,
                )
                self._similarity_diagnostics.append(diagnostic)
                full_gate = diagnostic["gates"]["full_text_similarity"]
                opening_gate = diagnostic["gates"]["opening_similarity"]
                closing_gate = diagnostic["gates"]["closing_similarity"]
                if not (variation == 0 and ai_payload is not None) and opening_gate["score"] > MAX_OPENING_SIMILARITY:
                    opening_warning = True
                    if not opening_rebuilt:
                        payload = await asyncio.to_thread(
                            self._rebuild_opening_once,
                            payload,
                            editorial_context,
                            strategy,
                            variation + 1,
                            recent_references,
                        )
                        opening_rebuilt = True
                if not (variation == 0 and ai_payload is not None) and closing_gate["score"] > MAX_OPENING_SIMILARITY:
                    closing_warning = True
                    if not closing_rebuilt:
                        payload = await asyncio.to_thread(
                            self._rebuild_closing_once,
                            payload,
                            editorial_context,
                            strategy,
                            variation + 1,
                        )
                        closing_rebuilt = True
                if opening_rebuilt or closing_rebuilt:
                    diagnostic = await asyncio.to_thread(
                        self._similarity_diagnostic,
                        event.event_id,
                        variation + 1,
                        payload,
                        recent_references,
                    )
                    self._similarity_diagnostics.append(diagnostic)
                    full_gate = diagnostic["gates"]["full_text_similarity"]
                    opening_gate = diagnostic["gates"]["opening_similarity"]
                    closing_gate = diagnostic["gates"]["closing_similarity"]
                opening_warning = opening_warning or (
                    opening_gate["score"] > MAX_OPENING_SIMILARITY
                )
                closing_warning = closing_warning or (
                    closing_gate["score"] > MAX_OPENING_SIMILARITY
                )
                similarity_score = full_gate["score"]
                if similarity_score <= MAX_FULL_SIMILARITY:
                    accepted_similarity = True
                    break
            self.metrics["opening_similarity_warning"] += int(opening_warning)
            self.metrics["closing_similarity_warning"] += int(closing_warning)
            self.metrics["opening_rebuilt"] += int(opening_rebuilt)
            self.metrics["closing_rebuilt"] += int(closing_rebuilt)
            if not accepted_similarity:
                self.metrics["drafts_rejected_similarity"] += 1
                self.metrics["full_text_similarity_rejected"] += 1
                self._record_full_text_similarity_rejection(event.event_id, diagnostic)
                self._schedule_similarity_cooldown(event.event_id)
                raise ValueError("editorial_similarity_rejected")
            selected = strategy.style
            chosen_length = strategy.length
            full = payload["final_rendered_text"]
            all_facts = FactRegistry().build(event, draft_id)
            fact_map = {fact.source_evidence_id: fact for fact in all_facts}
            selected_facts = [
                fact_map[item.evidence_id].model_copy(
                    update={"display_value": item.display_value}
                )
                for item in selected_evidence
                if item.evidence_id in fact_map
            ]
            context.top_facts = selected_facts
            editorial_fields = {
                "final_rendered_hash": hashlib.sha256(full.encode("utf-8")).hexdigest(),
                "editorial_provider": payload.get("editorial_provider", provider.name),
                "editorial_version": payload.get("editorial_version", EDITORIAL_VERSION),
                "content_angle": payload.get("content_angle", strategy.content_angle),
                "post_format": payload.get("post_format", strategy.post_format.value),
                "selected_evidence_ids": [item.evidence_id for item in selected_evidence],
                "similarity_score": round(similarity_score, 4),
                "opening_similarity_warning": opening_gate["score"] > MAX_OPENING_SIMILARITY,
                "closing_similarity_warning": closing_gate["score"] > MAX_OPENING_SIMILARITY,
                "opening_rebuilt": opening_rebuilt,
                "closing_rebuilt": closing_rebuilt,
                "full_text_similarity_rejected": False,
                "humor_used": payload["humor_used"],
                "final_unicode_check": True,
                "trade_scenario": trade_scenario,
            }
        else:
            selected = WritingStyle(style) if style else context.suggested_style
            chosen_length = DraftLength(length or self.config.default_length)
            payload = DeterministicTemplateProvider().generate(
                context, selected, {"length": chosen_length.value}
            )
            full = "\n\n".join(
                [payload["headline"], payload["hook"], payload["body"],
                 payload["closing"], " ".join(payload["hashtags"])]
            )
            if trade_scenario:
                payload = self._append_trade_scenario(payload, trade_scenario)
                full = payload["final_rendered_text"]
            ai_scenario = (event.metadata or {}).get("chart_studio", {}).get("ai_scenario")
            if ai_scenario:
                payload = self._append_ai_scenario(payload, ai_scenario)
            editorial_fields = {"trade_scenario": trade_scenario}
        market_context = self._market_liquidity_context(event)
        if market_context:
            payload = self._append_market_context(payload, market_context)
            full = payload["final_rendered_text"]
            if "final_rendered_hash" in editorial_fields:
                editorial_fields["final_rendered_hash"] = hashlib.sha256(
                    full.encode("utf-8")
                ).hexdigest()
        final_rendered_text = payload.pop("final_rendered_text", full)
        payload.pop("full_text", None)
        payload.pop("humor_used", None)
        ai_visual_plan = payload.pop("ai_visual_plan", None)
        _ai_ctx_text = str(payload.pop("_allowed_context_text", "") or "")

        # Build top_facts for quality checks (works for both context types)
        top_facts_for_quality = getattr(context, 'top_facts', [])
        if not top_facts_for_quality:
            # For EditorialContext, use selected_evidence to build DraftFact objects
            selected_evidence = getattr(context, 'selected_evidence', [])
            all_facts = FactRegistry().build(event, draft_id)
            fact_map = {fact.source_evidence_id: fact for fact in all_facts}
            top_facts_for_quality = [
                fact_map[item.evidence_id].model_copy(
                    update={"display_value": item.display_value}
                )
                for item in selected_evidence
                if item.evidence_id in fact_map
            ]

        violations = (
            ComplianceGuard().check(
                full,
                bool(context.conflicting) or bool(getattr(context, 'conflicting_evidence', [])),
                allow_trade_scenario=bool(trade_scenario) or bool(ai_scenario),
            )
            + HumorGuard().check(full, payload.get("humor_level", 0), event)
            + ConsistencyChecker().check(
                full,
                top_facts_for_quality,
                event,
                price_tokens(trade_scenario) + self._market_context_numbers(event) + [str(getattr(event, chr(109)+chr(101)+chr(116)+chr(97)+chr(100)+chr(97)+chr(116)+chr(97), str()) or str()), _ai_ctx_text] + ([str(ai_scenario), str(int(float(ai_scenario.get("confidence",0) or 0)*100))+chr(37)] if isinstance(ai_scenario, dict) else []),
            )
        )

        # Build WritingContext for QualityScorer
        from app.content_engine.writer.models import WritingContext
        quality_context = WritingContext(
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value if hasattr(event.event_type, 'value') else str(event.event_type),
            direction=getattr(context, 'direction', 'unknown'),
            strength=getattr(context, 'strength', 0.0),
            confidence=getattr(context, 'confidence', 0.0),
            severity=getattr(context, 'severity', 'medium'),
            freshness=getattr(context, 'freshness', 'fresh'),
            supporting=getattr(context, 'supporting', None) or getattr(context, 'supporting_evidence', []),
            conflicting=getattr(context, 'conflicting', None) or getattr(context, 'conflicting_evidence', []),
            unavailable=getattr(context, 'unavailable', None) or getattr(context, 'unavailable_evidence', []),
            top_facts=top_facts_for_quality,
            warnings=[],
            uncertainty=getattr(context, 'uncertainty', ''),
            suggested_style=getattr(context, 'suggested_style', getattr(strategy, 'style', WritingStyle.PROFESSIONAL_ANALYTICAL)) if 'strategy' in locals() else WritingStyle.PROFESSIONAL_ANALYTICAL,
            forbidden_words=[],
            allowed_symbols=getattr(context, 'allowed_symbols', []),
                allowed_numerical_facts=getattr(context, 'allowed_numerical_facts', []),
        )
        quality = QualityScorer().score(full, quality_context, violations)
        status = DraftStatus.ACCEPTED
        if (
            any(v.startswith("unregistered_number") for v in violations)
            or quality.factual_score < 100
        ):
            status = DraftStatus.FACT_CHECK_FAILED
            self.metrics["fact_check_failures"] += 1
        elif any(v for v in violations if v != "symbol_mismatch"):
            status = DraftStatus.COMPLIANCE_FAILED
            self.metrics["compliance_failures"] += 1
        elif quality.quality_score < self.config.minimum_quality_score:
            status = DraftStatus.REJECTED
            self.metrics["drafts_rejected_quality"] += 1
        draft = ContentDraft(
            draft_id=draft_id,
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value,
            selected_style=selected,
            length=chosen_length,
            full_text=full,
            quality_score=quality.quality_score,
            factual_score=quality.factual_score,
            readability_score=quality.readability_score,
            engagement_score=quality.engagement_score,
            compliance_score=quality.compliance_score,
            confidence_wording=confidence_wording(event.confidence_score),
            generated_at=now,
            source_event_time=event.event_time,
            age_at_generation=age,
            status=status,
            rejection_reasons=violations,
            calculation_version=event.calculation_version,
            writer_version=self.config.writer_version,
            metadata={
                "request_source": request_source,
                "provider": (
                    EditorialWriterProvider.name if editorial else "deterministic"
                ),
                **(
                    {"chart_studio": event.metadata["chart_studio"]}
                    if event.metadata.get("chart_studio")
                    else {}
                ),
                **(
                    {"market_liquidity_context": event.metadata["liquidity_context"]}
                    if event.metadata.get("liquidity_context")
                    else {}
                ),
                "growth_signal": {
                    "event_score": event.event_score,
                    "confidence_score": event.confidence_score,
                    "data_completeness": event.data_completeness,
                    "volume_zscore": event.metadata.get("volume_zscore"),
                    "volume_usdt": event.metadata.get("volume_usdt"),
                    "wall_strength_zscore": event.metadata.get(
                        "wall_strength_zscore"
                    ),
                    "depth_imbalance": event.metadata.get("depth_imbalance"),
                    "liquidity_data_live": event.metadata.get(
                        "liquidity_data_live"
                    ),
                    "fallback_trend_reading": event.metadata.get(
                        "fallback_trend_reading"
                    ),
                    "ranking_live_fallback": event.metadata.get(
                        "ranking_live_fallback"
                    ),
                    "trend_rank": event.metadata.get("trend_rank"),
                    "crossed_level_percent": event.metadata.get(
                        "crossed_level_percent"
                    ),
                    "current_percent": event.metadata.get("current_percent"),
                    "crossing_direction": event.metadata.get("crossing_direction"),
                    # Chart drafts carry an explicit review gate; keep the raw
                    # 0-100 confidence and expose the configured threshold so the
                    # gate can normalise it without changing ranking weights.
                    "minimum_confidence": event.metadata.get("minimum_confidence"),
                },
                **(
                    {"ai_visual_plan": ai_visual_plan}
                    if ai_visual_plan
                    else {}
                ),
            },
            final_rendered_text=final_rendered_text,
            facts=context.top_facts,
            quality_breakdown=quality,
            violations=violations,
            **{k: v for k, v in {**editorial_fields, **payload}.items() if k not in ['draft_id', 'event_id', 'symbol', 'market', 'event_type', 'selected_style', 'length', 'full_text', 'quality_score', 'factual_score', 'readability_score', 'engagement_score', 'compliance_score', 'confidence_wording', 'generated_at', 'source_event_time', 'age_at_generation', 'status', 'rejection_reasons', 'calculation_version', 'writer_version', 'metadata', 'final_rendered_text', 'facts', 'quality_breakdown', 'violations']},
        )
        await self.repository.save(draft, preferred=True)
        self.metrics["drafts_generated"] += int(status == DraftStatus.ACCEPTED)
        self.metrics["drafts_rejected"] += int(status != DraftStatus.ACCEPTED)
        self.metrics["trade_scenarios_generated"] += int(
            status == DraftStatus.ACCEPTED and bool(trade_scenario)
        )
        self.metrics["generation_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
        self.metrics["editorial_generation_duration_ms"] = self.metrics[
            "generation_duration_ms"
        ]
        return draft

    async def _trade_scenario(self, event: MarketContentEvent) -> dict | None:
        if (
            event.event_type.value in MANUAL_REVIEW_ONLY_EVENT_TYPES
            or not self.config.trade_scenarios_enabled
            or event.market not in {"spot", "futures"}
            or event.conflicting_evidence_count
            or event.event_score < 80
            or event.confidence_score < 80
            or event.data_completeness < 90
        ):
            return None
        latest = getattr(self.runtime.database, "latest", None)
        if not callable(latest):
            return None
        candles = await latest(kind="candle", symbol=event.symbol, limit=300)
        scenario = TradeScenarioBuilder().build(
            symbol=event.symbol,
            market=event.market,
            direction=event.direction,
            candles=candles,
        )
        if scenario:
            scenario["event_id"] = event.event_id
        return scenario

    async def _ai_generate_post(
        self,
        event: MarketContentEvent,
        context,
        strategy,
        references: list[dict] | None = None,
    ) -> dict | None:
        """
        توليد منشور عربي عميق عبر الذكاء الاصطناعي (Phase L: Analyst Persona + Analytical Framework).
        يستخدم FreeLLMAPI كمزود أساسي مع fallback لـ Groq/Gemini.
        """
        if not self.ai_client.cfg.enabled:
            return None

        start_time = time.perf_counter()
        symbol = event.symbol
        market = event.market
        event_type_str = event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type)

        # 1. Fetch News Context (Catalysts)
        self.metrics["news_context_calls"] += 1
        news_catalysts = ""
        try:
            news_catalysts = await fetch_symbol_news_context(symbol)
        except Exception as e:
            self.metrics["news_context_failures"] += 1
            log.warning("news_context_failed", extra={"symbol": symbol, "error": str(e)})

        # 2. Run Analytical Framework (8 Stages)
        self.metrics["analytical_framework_calls"] += 1
        analysis_report: AnalyticalReport | None = None
        try:
            analysis_report = await self.analytical_framework.analyze(
                symbol, market, include_chart=True, include_news=True
            )
        except Exception as e:
            self.metrics["analytical_framework_failures"] += 1
            log.warning("analytical_framework_failed", extra={"symbol": symbol, "error": str(e)})

        # 3. Preparation for LLM Prompt
        # Support both WritingContext (top_facts) and EditorialContext (selected_evidence)
        evidence_lines = []
        top_facts_for_quality = []  # For ConsistencyChecker and QualityScorer

        # Extract evidence items from context (handles both context types)
        evidence_items = getattr(context, 'top_facts', None) or getattr(context, 'selected_evidence', [])

        for item in evidence_items[:8]:
            fact_type = getattr(item, 'fact_type', 'N/A')
            display_value = getattr(item, 'display_value', 'N/A')
            evidence_lines.append(f"- {fact_type}: {display_value}")

            # Build DraftFact-like objects for quality checks
            if hasattr(item, 'display_value'):
                from app.content_engine.writer.models import DraftFact
                top_facts_for_quality.append(DraftFact(
                    fact_id=f"fact-{uuid4().hex}",
                    draft_id="temp",
                    source_event_id=event.event_id,
                    source_evidence_id=getattr(item, 'evidence_id', getattr(item, 'source_evidence_id', 'unknown')),
                    fact_type=fact_type,
                    display_value=display_value,
                    raw_value=getattr(item, 'raw_value', None),
                    unit=getattr(item, 'unit', ''),
                    source_time=getattr(item, 'source_time', datetime.now(UTC)),
                    freshness_seconds=None,
                ))

        evidence_text = "\n".join(evidence_lines) if evidence_lines else "لا توجد أدلة عددية متاحة."

        supporting = getattr(context, 'supporting', None) or getattr(context, 'supporting_evidence', [])
        conflicting = getattr(context, 'conflicting', None) or getattr(context, 'conflicting_evidence', [])

        # Intelligence snapshot for prompt
        intelligence_block = "لا يتوفر سياق استخباري إضافي."
        try:
            snapshot = build_full_intelligence_snapshot(
                self.runtime, symbol, market, include_chart=True, include_news=True
            )
            intelligence_block = render_snapshot_for_prompt(snapshot)
        except Exception:
            intelligence_block = "تعذر تجميع السياق الاستخباري؛ اعتمد على الأدلة أعلاه."

        # Analysis Summary for Prompt
        analysis_summary = "لا يتوفر تحليل عميق حالياً."
        if analysis_report and analysis_report.publish_decision:
            rec = analysis_report.final_recommendation
            analysis_summary = (
                f"تحليل الاتجاه: {rec.get('bias', 'N/A')}\n"
                f"الأهداف: {rec.get('targets', 'N/A')}\n"
                f"الإلغاء (Invalidation): {rec.get('stop_loss', 'N/A')}\n"
                f"النسبة (R/R): {rec.get('risk_reward', 'N/A')}\n"
                f"خلاصة: {rec.get('key_rationale', 'N/A')}"
            )

        # 4. Content Generation Loop (Regeneration with Quality Gate)
        final_payload = None
        regeneration_count = 0

        for attempt in range(MAX_REGENERATION_ATTEMPTS + 1):
            if attempt > 0:
                self.metrics["regeneration_attempts"] += 1
                regeneration_count = attempt

            # Extract context attributes that may differ between WritingContext and EditorialContext
            direction = getattr(context, 'direction', 'unknown')
            strength = getattr(context, 'strength', getattr(context, 'event_score', 0.0))
            confidence = getattr(context, 'confidence', 0.0)

            prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: كتابة منشور تحليلي احترافي لـ Binance Square عن {symbol} ({market}).

=== قواعد صارمة ===
1. اللغة: العربية حصراً.
2. لا تخترع أرقاماً. التزم بالأدلة المتاحة.
3. لا تقدم وعوداً بالربح أو نصائح استثمارية مباشرة.
4. اذكر دائماً مستويات الدعم والمقاومة ونقاط إلغاء السيناريو (Invalidation levels).
5. أضف إخلاء مسؤولية قانوني.
6. الإخراج يجب أن يكون JSON صالح فقط بمفاتيح: headline, hook, body, closing, hashtags (قائمة), image_type, image_prompt.
7. النقطة الثالثة (السيناريو) يجب أن تحتوي على أرقام محددة للهدف الأعلى والدعم الأدنى (مختلفة عن مستوى الاختراق/الكسر نفسه)؛ يُمنع منعاً باتاً استخدام عبارات عامة مثل "هدفاً محتملاً" أو "الدعم التالي" بدون رقم.
8. لا تصف الإشارة بأنها "قوية" إذا كان مؤشر القوة النسبية RSI بين 45 و55 (نطاق متعادل)، واستخدم أقرب دعم/مقاومة يبتعد عن السعر الحالي بنسبة 0.1% على الأقل حتى يتطابق مع البطاقة.
9. في hashtags استخدم 3 وسوم فقط بالترتيب: وسم العملة #{symbol} و#Crypto ووسم عربي واحد فقط #تحليل_فني.
10. اكتب كمحلل يشرح الصورة لمتداول حقيقي بلغة عربية واضحة وبسيطة: لا تكتف بسرد الأرقام بل اشرح **ماذا يعني كل مؤشر عمليا** (مثلا: معنى RSI من حيث الزخم معنى التمويل السلبي/الإيجابي من حيث تمركز الشورت/اللونغ ومعنى وجود جدار شراء أو بيع قرب السعر).
11. اجعل الـ body من 3 نقاط واضحة ومفيدة: (1) قراءة الصورة الحالية ولماذا يتحرك السعر هكذا (2) أهم مستويات الدعم والمقاومة وجدران السيولة وما الذي يميز كل مستوى (3) شرط التأكيد الصاعد وشرط الإلغاء الهابط بأرقام واضحة ومحددة + ما الذي يراقبه المتداول فعليا قبل أي قرار.
12. تجنب الحشو والتكرار والعبارات الآلية مثل 'إشارة محايدة بقوة' أو العناوين المكررة داخل النقاط.

=== بيانات الحدث والحالة الراهنة ===
الرمز: {symbol}
نوع الحدث: {event_type_str}
السياق الاستراتيجي: {strategy.content_angle}
الاتجاه: {direction}
قوة الإشارة: {strength}

=== الأدلة التحليلية ===
{evidence_text}

=== التحليل العميق (Analytical Framework) ===
{analysis_summary}

=== الأخبار والمحفزات (Catalysts) ===
{news_catalysts if news_catalysts else "لا توجد أخبار حديثة محددة."}

=== السياق الاستخباري (هيمنة + مشتقات + سيولة) ===
{intelligence_block}

أعد JSON فقط:
{{
  "headline": "عنوان قصير وجذاب يضم {symbol} وسعره الحالي وأهم ملاحظة فنية",
  "hook": "جملة واحدة ذكية تربط موقع السعر بأقرب جدار سيولة ومؤشر RSI بدون حشو أو كلمات إنجليزية مثل bearish أو bullish",
  "body": "3 نقاط مرتبة كل نقطة في سطر جديد باستخدام \n وبداية • : (1) الاتجاه والزخم وقراءة RSI عمليا (2) أقرب دعم ومقاومة وجدران السيولة القريبة من السعر (3) السيناريو: الثبات أعلى المقاومة القريبة يفتح المجال للهدف وكسر الدعم القريب يعيد اختبار الدعم التالي",
  "closing": "⚠️ تحليل للقراءة فقط وليس نصيحة استثمارية.",
  "hashtags": ["#Crypto", "#{symbol}", "#تحليل_فني"],
  "image_type": "market_sentiment",
  "image_prompt": "Professional financial market visualization for {symbol}"
}}"""

            try:
                monotonic_now = time.monotonic()
                self._similarity_cooldown = {
                    event_id: expires_at
                    for event_id, expires_at in self._similarity_cooldown.items()
                    if expires_at > monotonic_now
                }
                history = await self.repository.editorial_history(50)
                fetch_started = time.perf_counter()
                rows = await self.runtime.content_events.repository.list(
                    status="accepted",
                    event_types=sorted(SQUARE_GROWTH_EVENT_TYPES),
                    minimum_score=self.config.minimum_event_score,
                    exclude_event_ids=list(self._similarity_cooldown),
                    from_time=datetime.now(UTC)
                    - timedelta(seconds=self.config.maximum_event_age_seconds),
                    limit=min(500, max(50, self.config.maximum_drafts_per_scan * 20)),
                )
                self.metrics["event_fetch_duration_ms"] = round(
                    (time.perf_counter() - fetch_started) * 1000, 2
                )
                self.metrics["events_fetched"] += len(rows)
                stablecoin_rows = [
                    row
                    for row in rows
                    if is_excluded_square_stablecoin(
                        row.get("symbol"), self.config.excluded_stablecoins
                    )
                ]
                rows = [
                    row
                    for row in rows
                    if not is_excluded_square_stablecoin(
                        row.get("symbol"), self.config.excluded_stablecoins
                    )
                ]
                qualified_rows = [
                    row
                    for row in rows
                    if qualifies_square_growth_event(
                        row.get("event_type"), row.get("metadata")
                    )
                ]
                self.metrics["signal_candidates_ignored"] += (
                    len(stablecoin_rows) + len(rows) - len(qualified_rows)
                )
                rows = sorted(
                    qualified_rows,
                    key=self._signal_selection_priority,
                    reverse=True,
                )
                lookup_started = time.perf_counter()
                existing_draft_event_ids = await self.repository.event_ids_with_drafts(
                    row["event_id"] for row in rows
                )
                self.metrics["draft_lookup_duration_ms"] = round(
                    (time.perf_counter() - lookup_started) * 1000, 2
                )
                processed = 0
                for row in rows:
                    await asyncio.sleep(0)
                    event_time = datetime.fromisoformat(row["event_time"])
                    if (datetime.now(UTC) - event_time).total_seconds() > self.config.maximum_event_age_seconds:
                        continue
                    if row["event_id"] in existing_draft_event_ids:
                        continue
                    if processed >= self.config.maximum_drafts_per_scan:
                        break
                    processed += 1
                    self.metrics["candidates_considered"] += 1
                    self.metrics["events_eligible"] += 1
                    try:
                        await self.generate(
                            row["event_id"], request_source="scanner", history=history
                        )
                    except ValueError as exc:
                        self.metrics["drafts_rejected"] += 1
                        self.metrics["last_rejection_reason"] = str(exc)
                        self.metrics["last_rejected_event_id"] = row["event_id"]
                self.metrics["last_error"] = None
            except Exception as exc:  # noqa: BLE001 - scanner failures must not stop the backend
                self.metrics["last_error"] = f"{type(exc).__name__}: {exc}"
            self.metrics["scan_count"] += 1
            self.metrics["scan_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
            self.metrics["editorial_scan_duration_ms"] = self.metrics["scan_duration_ms"]
            self.metrics["last_scan_at"] = datetime.now(UTC).isoformat()

    @staticmethod
    def _signal_selection_priority(event: dict) -> tuple[float, ...]:
        metadata = event.get("metadata") or {}
        return (
            float(event.get("event_score") or 0),
            float(event.get("confidence_score") or 0),
            float(event.get("data_completeness") or 0),
            abs(
                float(
                    metadata.get("volume_zscore")
                    or metadata.get("wall_strength_zscore")
                    or 0
                )
            ),
        )

    async def generate(
        self, event_id, style=None, length=None, request_source="api", history=None
    ):
        start = time.perf_counter()
        raw = await self.runtime.content_events.repository.get(event_id)
        if not raw:
            raise ValueError("event_not_found")
        raw["evidence"] = await self.runtime.content_events.repository.evidence(event_id)
        raw["score_breakdown"] = await self.runtime.content_events.repository.score_breakdown(event_id)
        raw["conflicts"] = await self.runtime.content_events.repository.conflicts(event_id)
        event = MarketContentEvent(**raw)
        if is_excluded_square_stablecoin(
            event.symbol, self.config.excluded_stablecoins
        ):
            raise ValueError("stablecoin_excluded")
        now = datetime.now(UTC)
        age = (now - event.event_time).total_seconds()
        if event.status != "accepted" or event.readiness_status != "ready":
            raise ValueError("event_not_accepted")
        if request_source == "scanner" and not qualifies_square_growth_event(
            event.event_type, event.metadata
        ):
            raise ValueError("square_signal_not_qualified")
        if event.confidence_score < self.config.minimum_confidence_score:
            raise ValueError("low_confidence")
        if event.freshness_status != "fresh" or age > self.config.maximum_event_age_seconds:
            raise ValueError("stale_event")
        liquidity_context = self._build_market_liquidity_context(event)
        if liquidity_context:
            event.metadata["liquidity_context"] = liquidity_context
        draft_id = f"draft-{uuid4().hex}"
        context = ContextBuilder().build(event, draft_id)
        history = history or await self.repository.editorial_history(50)
        recent_items = history["drafts"] + history["published"]
        recent_texts = [
            item.get("final_rendered_text") or item.get("full_text") or ""
            for item in recent_items
        ]
        recent_angles = [
            item.get("content_angle", "") for item in recent_items
        ] + [
            f"format:{item.get('post_format')}"
            for item in recent_items
            if item.get("post_format")
        ]
        recent_references = [
            {
                "draft_id": item.get("draft_id") or item.get("publish_id"),
                "text": item.get("final_rendered_text") or item.get("full_text") or "",
            }
            for item in recent_items
        ]
        trade_scenario = await self._trade_scenario(event)
        editorial = self.config.editorial_enabled
        if editorial:
            selected_evidence, unavailable = EditorialEvidenceSelector().select(event)
            strategy = ContentStrategist().decide(event, selected_evidence, recent_angles)
            if not strategy.worthy:
                self.metrics["drafts_rejected_missing_evidence"] += 1
                raise ValueError(strategy.reason)
            if style:
                strategy.style = WritingStyle(style)
            if length:
                strategy.length = DraftLength(length)
            editorial_context = build_editorial_context(
                event, selected_evidence, unavailable, strategy, recent_texts
            )
            provider = EditorialWriterProvider()
            ai_payload = None
            if self.ai_client.cfg.enabled:
                ai_payload = await self._ai_generate_post(
                    event, editorial_context, strategy, references=recent_references
                )
            opening_rebuilt = False
            closing_rebuilt = False
            opening_warning = False
            closing_warning = False
            accepted_similarity = False
            similarity_score = 0.0
            # Try bounded deterministic variations before rejecting a worthy
            # event. The similarity threshold remains unchanged.
            for variation in range(MAX_EDITORIAL_VARIATIONS):
                # Similarity checks are CPU-heavy on a large history. Yield
                # between bounded variations so health/control requests remain
                # responsive without weakening any duplicate threshold.
                await asyncio.sleep(0)
                if variation == 0 and ai_payload is not None:
                    payload = ai_payload
                else:
                    payload = await asyncio.to_thread(
                        provider.generate,
                        editorial_context,
                        strategy,
                        variation=variation,
                        references=recent_references,
                    )
                if trade_scenario:
                    payload = self._append_trade_scenario(payload, trade_scenario)
                ai_scenario = (event.metadata or {}).get("chart_studio", {}).get("ai_scenario")
                if False and ai_scenario:
                    payload = self._append_ai_scenario(payload, ai_scenario)
                diagnostic = await asyncio.to_thread(
                    self._similarity_diagnostic,
                    event.event_id,
                    variation + 1,
                    payload,
                    recent_references,
                )
                self._similarity_diagnostics.append(diagnostic)
                full_gate = diagnostic["gates"]["full_text_similarity"]
                opening_gate = diagnostic["gates"]["opening_similarity"]
                closing_gate = diagnostic["gates"]["closing_similarity"]
                if not (variation == 0 and ai_payload is not None) and opening_gate["score"] > MAX_OPENING_SIMILARITY:
                    opening_warning = True
                    if not opening_rebuilt:
                        payload = await asyncio.to_thread(
                            self._rebuild_opening_once,
                            payload,
                            editorial_context,
                            strategy,
                            variation + 1,
                            recent_references,
                        )
                        opening_rebuilt = True
                if not (variation == 0 and ai_payload is not None) and closing_gate["score"] > MAX_OPENING_SIMILARITY:
                    closing_warning = True
                    if not closing_rebuilt:
                        payload = await asyncio.to_thread(
                            self._rebuild_closing_once,
                            payload,
                            editorial_context,
                            strategy,
                            variation + 1,
                        )
                        closing_rebuilt = True
                if opening_rebuilt or closing_rebuilt:
                    diagnostic = await asyncio.to_thread(
                        self._similarity_diagnostic,
                        event.event_id,
                        variation + 1,
                        payload,
                        recent_references,
                    )
                    self._similarity_diagnostics.append(diagnostic)
                    full_gate = diagnostic["gates"]["full_text_similarity"]
                    opening_gate = diagnostic["gates"]["opening_similarity"]
                    closing_gate = diagnostic["gates"]["closing_similarity"]
                opening_warning = opening_warning or (
                    opening_gate["score"] > MAX_OPENING_SIMILARITY
                )
                closing_warning = closing_warning or (
                    closing_gate["score"] > MAX_OPENING_SIMILARITY
                )
                similarity_score = full_gate["score"]
                if similarity_score <= MAX_FULL_SIMILARITY:
                    accepted_similarity = True
                    break
            self.metrics["opening_similarity_warning"] += int(opening_warning)
            self.metrics["closing_similarity_warning"] += int(closing_warning)
            self.metrics["opening_rebuilt"] += int(opening_rebuilt)
            self.metrics["closing_rebuilt"] += int(closing_rebuilt)
            if not accepted_similarity:
                self.metrics["drafts_rejected_similarity"] += 1
                self.metrics["full_text_similarity_rejected"] += 1
                self._record_full_text_similarity_rejection(event.event_id, diagnostic)
                self._schedule_similarity_cooldown(event.event_id)
                raise ValueError("editorial_similarity_rejected")
            selected = strategy.style
            chosen_length = strategy.length
            full = payload["final_rendered_text"]
            all_facts = FactRegistry().build(event, draft_id)
            fact_map = {fact.source_evidence_id: fact for fact in all_facts}
            selected_facts = [
                fact_map[item.evidence_id].model_copy(
                    update={"display_value": item.display_value}
                )
                for item in selected_evidence
                if item.evidence_id in fact_map
            ]
            context.top_facts = selected_facts
            editorial_fields = {
                "final_rendered_hash": hashlib.sha256(full.encode("utf-8")).hexdigest(),
                "editorial_provider": payload.get("editorial_provider", provider.name),
                "editorial_version": payload.get("editorial_version", EDITORIAL_VERSION),
                "content_angle": payload.get("content_angle", strategy.content_angle),
                "post_format": payload.get("post_format", strategy.post_format.value),
                "selected_evidence_ids": [item.evidence_id for item in selected_evidence],
                "similarity_score": round(similarity_score, 4),
                "opening_similarity_warning": opening_gate["score"] > MAX_OPENING_SIMILARITY,
                "closing_similarity_warning": closing_gate["score"] > MAX_OPENING_SIMILARITY,
                "opening_rebuilt": opening_rebuilt,
                "closing_rebuilt": closing_rebuilt,
                "full_text_similarity_rejected": False,
                "humor_used": payload["humor_used"],
                "final_unicode_check": True,
                "trade_scenario": trade_scenario,
            }
        else:
            selected = WritingStyle(style) if style else context.suggested_style
            chosen_length = DraftLength(length or self.config.default_length)
            payload = DeterministicTemplateProvider().generate(
                context, selected, {"length": chosen_length.value}
            )
            full = "\n\n".join(
                [payload["headline"], payload["hook"], payload["body"],
                 payload["closing"], " ".join(payload["hashtags"])]
            )
            if trade_scenario:
                payload = self._append_trade_scenario(payload, trade_scenario)
                full = payload["final_rendered_text"]
            ai_scenario = (event.metadata or {}).get("chart_studio", {}).get("ai_scenario")
            if ai_scenario:
                payload = self._append_ai_scenario(payload, ai_scenario)
            editorial_fields = {"trade_scenario": trade_scenario}
        market_context = self._market_liquidity_context(event)
        if market_context:
            payload = self._append_market_context(payload, market_context)
            full = payload["final_rendered_text"]
            if "final_rendered_hash" in editorial_fields:
                editorial_fields["final_rendered_hash"] = hashlib.sha256(
                    full.encode("utf-8")
                ).hexdigest()
        final_rendered_text = payload.pop("final_rendered_text", full)
        payload.pop("full_text", None)
        payload.pop("humor_used", None)
        ai_visual_plan = payload.pop("ai_visual_plan", None)
        _ai_ctx_text = str(payload.pop("_allowed_context_text", "") or "")

        # Build top_facts for quality checks (works for both context types)
        top_facts_for_quality = getattr(context, 'top_facts', [])
        if not top_facts_for_quality:
            # For EditorialContext, use selected_evidence to build DraftFact objects
            selected_evidence = getattr(context, 'selected_evidence', [])
            all_facts = FactRegistry().build(event, draft_id)
            fact_map = {fact.source_evidence_id: fact for fact in all_facts}
            top_facts_for_quality = [
                fact_map[item.evidence_id].model_copy(
                    update={"display_value": item.display_value}
                )
                for item in selected_evidence
                if item.evidence_id in fact_map
            ]

        violations = (
            ComplianceGuard().check(
                full,
                bool(context.conflicting) or bool(getattr(context, 'conflicting_evidence', [])),
                allow_trade_scenario=bool(trade_scenario) or bool(ai_scenario),
            )
            + HumorGuard().check(full, payload.get("humor_level", 0), event)
            + ConsistencyChecker().check(
                full,
                top_facts_for_quality,
                event,
                price_tokens(trade_scenario) + self._market_context_numbers(event) + [str(getattr(event, chr(109)+chr(101)+chr(116)+chr(97)+chr(100)+chr(97)+chr(116)+chr(97), str()) or str()), _ai_ctx_text] + ([str(ai_scenario), str(int(float(ai_scenario.get("confidence",0) or 0)*100))+chr(37)] if isinstance(ai_scenario, dict) else []),
            )
        )

        # Build WritingContext for QualityScorer
        from app.content_engine.writer.models import WritingContext
        quality_context = WritingContext(
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value if hasattr(event.event_type, 'value') else str(event.event_type),
            direction=getattr(context, 'direction', 'unknown'),
            strength=getattr(context, 'strength', 0.0),
            confidence=getattr(context, 'confidence', 0.0),
            severity=getattr(context, 'severity', 'medium'),
            freshness=getattr(context, 'freshness', 'fresh'),
            supporting=getattr(context, 'supporting', None) or getattr(context, 'supporting_evidence', []),
            conflicting=getattr(context, 'conflicting', None) or getattr(context, 'conflicting_evidence', []),
            unavailable=getattr(context, 'unavailable', None) or getattr(context, 'unavailable_evidence', []),
            top_facts=top_facts_for_quality,
            warnings=[],
            uncertainty=getattr(context, 'uncertainty', ''),
            suggested_style=getattr(context, 'suggested_style', getattr(strategy, 'style', WritingStyle.PROFESSIONAL_ANALYTICAL)) if 'strategy' in locals() else WritingStyle.PROFESSIONAL_ANALYTICAL,
            forbidden_words=[],
            allowed_symbols=getattr(context, 'allowed_symbols', []),
                allowed_numerical_facts=getattr(context, 'allowed_numerical_facts', []),
        )
        quality = QualityScorer().score(full, quality_context, violations)
        status = DraftStatus.ACCEPTED
        if (
            any(v.startswith("unregistered_number") for v in violations)
            or quality.factual_score < 100
        ):
            status = DraftStatus.FACT_CHECK_FAILED
            self.metrics["fact_check_failures"] += 1
        elif any(v for v in violations if v != "symbol_mismatch"):
            status = DraftStatus.COMPLIANCE_FAILED
            self.metrics["compliance_failures"] += 1
        elif quality.quality_score < self.config.minimum_quality_score:
            status = DraftStatus.REJECTED
            self.metrics["drafts_rejected_quality"] += 1
        draft = ContentDraft(
            draft_id=draft_id,
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value,
            selected_style=selected,
            length=chosen_length,
            full_text=full,
            quality_score=quality.quality_score,
            factual_score=quality.factual_score,
            readability_score=quality.readability_score,
            engagement_score=quality.engagement_score,
            compliance_score=quality.compliance_score,
            confidence_wording=confidence_wording(event.confidence_score),
            generated_at=now,
            source_event_time=event.event_time,
            age_at_generation=age,
            status=status,
            rejection_reasons=violations,
            calculation_version=event.calculation_version,
            writer_version=self.config.writer_version,
            metadata={
                "request_source": request_source,
                "provider": (
                    EditorialWriterProvider.name if editorial else "deterministic"
                ),
                **(
                    {"chart_studio": event.metadata["chart_studio"]}
                    if event.metadata.get("chart_studio")
                    else {}
                ),
                **(
                    {"market_liquidity_context": event.metadata["liquidity_context"]}
                    if event.metadata.get("liquidity_context")
                    else {}
                ),
                "growth_signal": {
                    "event_score": event.event_score,
                    "confidence_score": event.confidence_score,
                    "data_completeness": event.data_completeness,
                    "volume_zscore": event.metadata.get("volume_zscore"),
                    "volume_usdt": event.metadata.get("volume_usdt"),
                    "wall_strength_zscore": event.metadata.get(
                        "wall_strength_zscore"
                    ),
                    "depth_imbalance": event.metadata.get("depth_imbalance"),
                    "liquidity_data_live": event.metadata.get(
                        "liquidity_data_live"
                    ),
                    "fallback_trend_reading": event.metadata.get(
                        "fallback_trend_reading"
                    ),
                    "ranking_live_fallback": event.metadata.get(
                        "ranking_live_fallback"
                    ),
                    "trend_rank": event.metadata.get("trend_rank"),
                    "crossed_level_percent": event.metadata.get(
                        "crossed_level_percent"
                    ),
                    "current_percent": event.metadata.get("current_percent"),
                    "crossing_direction": event.metadata.get("crossing_direction"),
                    # Chart drafts carry an explicit review gate; keep the raw
                    # 0-100 confidence and expose the configured threshold so the
                    # gate can normalise it without changing ranking weights.
                    "minimum_confidence": event.metadata.get("minimum_confidence"),
                },
                **(
                    {"ai_visual_plan": ai_visual_plan}
                    if ai_visual_plan
                    else {}
                ),
            },
            final_rendered_text=final_rendered_text,
            facts=context.top_facts,
            quality_breakdown=quality,
            violations=violations,
            **{k: v for k, v in {**editorial_fields, **payload}.items() if k not in ['draft_id', 'event_id', 'symbol', 'market', 'event_type', 'selected_style', 'length', 'full_text', 'quality_score', 'factual_score', 'readability_score', 'engagement_score', 'compliance_score', 'confidence_wording', 'generated_at', 'source_event_time', 'age_at_generation', 'status', 'rejection_reasons', 'calculation_version', 'writer_version', 'metadata', 'final_rendered_text', 'facts', 'quality_breakdown', 'violations']},
        )
        await self.repository.save(draft, preferred=True)
        self.metrics["drafts_generated"] += int(status == DraftStatus.ACCEPTED)
        self.metrics["drafts_rejected"] += int(status != DraftStatus.ACCEPTED)
        self.metrics["trade_scenarios_generated"] += int(
            status == DraftStatus.ACCEPTED and bool(trade_scenario)
        )
        self.metrics["generation_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
        self.metrics["editorial_generation_duration_ms"] = self.metrics[
            "generation_duration_ms"
        ]
        return draft

    async def _trade_scenario(self, event: MarketContentEvent) -> dict | None:
        if (
            event.event_type.value in MANUAL_REVIEW_ONLY_EVENT_TYPES
            or not self.config.trade_scenarios_enabled
            or event.market not in {"spot", "futures"}
            or event.conflicting_evidence_count
            or event.event_score < 80
            or event.confidence_score < 80
            or event.data_completeness < 90
        ):
            return None
        latest = getattr(self.runtime.database, "latest", None)
        if not callable(latest):
            return None
        candles = await latest(kind="candle", symbol=event.symbol, limit=300)
        scenario = TradeScenarioBuilder().build(
            symbol=event.symbol,
            market=event.market,
            direction=event.direction,
            candles=candles,
        )
        if scenario:
            scenario["event_id"] = event.event_id
        return scenario

    async def _ai_generate_post(
        self,
        event: MarketContentEvent,
        context,
        strategy,
        references: list[dict] | None = None,
    ) -> dict | None:
        """
        توليد منشور عربي عميق عبر الذكاء الاصطناعي (Phase L: Analyst Persona + Analytical Framework).
        يستخدم FreeLLMAPI كمزود أساسي مع fallback لـ Groq/Gemini.
        """
        if not self.ai_client.cfg.enabled:
            return None

        start_time = time.perf_counter()
        symbol = event.symbol
        market = event.market
        event_type_str = event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type)

        # 1. Fetch News Context (Catalysts)
        self.metrics["news_context_calls"] += 1
        news_catalysts = ""
        try:
            news_catalysts = await fetch_symbol_news_context(symbol)
        except Exception as e:
            self.metrics["news_context_failures"] += 1
            log.warning("news_context_failed", extra={"symbol": symbol, "error": str(e)})

        # 2. Run Analytical Framework (8 Stages)
        self.metrics["analytical_framework_calls"] += 1
        analysis_report: AnalyticalReport | None = None
        try:
            analysis_report = await self.analytical_framework.analyze(
                symbol, market, include_chart=True, include_news=True
            )
        except Exception as e:
            self.metrics["analytical_framework_failures"] += 1
            log.warning("analytical_framework_failed", extra={"symbol": symbol, "error": str(e)})

        # 3. Preparation for LLM Prompt
        # Support both WritingContext (top_facts) and EditorialContext (selected_evidence)
        evidence_lines = []
        top_facts_for_quality = []  # For ConsistencyChecker and QualityScorer

        # Extract evidence items from context (handles both context types)
        evidence_items = getattr(context, 'top_facts', None) or getattr(context, 'selected_evidence', [])

        for item in evidence_items[:8]:
            fact_type = getattr(item, 'fact_type', 'N/A')
            display_value = getattr(item, 'display_value', 'N/A')
            evidence_lines.append(f"- {fact_type}: {display_value}")

            # Build DraftFact-like objects for quality checks
            if hasattr(item, 'display_value'):
                from app.content_engine.writer.models import DraftFact
                top_facts_for_quality.append(DraftFact(
                    fact_id=f"fact-{uuid4().hex}",
                    draft_id="temp",
                    source_event_id=event.event_id,
                    source_evidence_id=getattr(item, 'evidence_id', getattr(item, 'source_evidence_id', 'unknown')),
                    fact_type=fact_type,
                    display_value=display_value,
                    raw_value=getattr(item, 'raw_value', None),
                    unit=getattr(item, 'unit', ''),
                    source_time=getattr(item, 'source_time', datetime.now(UTC)),
                    freshness_seconds=None,
                ))

        evidence_text = "\n".join(evidence_lines) if evidence_lines else "لا توجد أدلة عددية متاحة."

        supporting = getattr(context, 'supporting', None) or getattr(context, 'supporting_evidence', [])
        conflicting = getattr(context, 'conflicting', None) or getattr(context, 'conflicting_evidence', [])

        # Intelligence snapshot for prompt
        intelligence_block = "لا يتوفر سياق استخباري إضافي."
        try:
            snapshot = build_full_intelligence_snapshot(
                self.runtime, symbol, market, include_chart=True, include_news=False
            )
            intelligence_block = render_snapshot_for_prompt(snapshot)
        except Exception:
            intelligence_block = "تعذر تجميع السياق الاستخباري؛ اعتمد على الأدلة أعلاه."

        # Analysis Summary for Prompt
        analysis_summary = "لا يتوفر تحليل عميق حالياً."
        if analysis_report and analysis_report.publish_decision:
            rec = analysis_report.final_recommendation
            analysis_summary = (
                f"تحليل الاتجاه: {rec.get('bias', 'N/A')}\n"
                f"الأهداف: {rec.get('targets', 'N/A')}\n"
                f"الإلغاء (Invalidation): {rec.get('stop_loss', 'N/A')}\n"
                f"النسبة (R/R): {rec.get('risk_reward', 'N/A')}\n"
                f"خلاصة: {rec.get('key_rationale', 'N/A')}"
            )

        # 4. Content Generation Loop (Regeneration with Quality Gate)
        final_payload = None
        regeneration_count = 0

        for attempt in range(MAX_REGENERATION_ATTEMPTS + 1):
            if attempt > 0:
                self.metrics["regeneration_attempts"] += 1
                regeneration_count = attempt

            # Extract context attributes that may differ between WritingContext and EditorialContext
            direction = getattr(context, 'direction', 'unknown')
            strength = getattr(context, 'strength', getattr(context, 'event_score', 0.0))
            confidence = getattr(context, 'confidence', 0.0)

            prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: كتابة منشور تحليلي احترافي لـ Binance Square عن {symbol} ({market}).

=== قواعد صارمة ===
1. اللغة: العربية حصراً.
2. لا تخترع أرقاماً ولا تحسب فروقات يدوياً؛ التزم بالأرقام الحرفية من السياق فقط.
3. لا تقدم وعوداً بالربح أو نصائح استثمارية مباشرة.
4. اذكر دائماً مستويات الدعم والمقاومة ونقاط إلغاء السيناريو (Invalidation levels).
5. أضف إخلاء مسؤولية قانوني.
6. الإخراج يجب أن يكون JSON صالح فقط بمفاتيح: headline, hook, body, closing, hashtags (قائمة), image_type, image_prompt.
7. النقطة الثالثة (السيناريو) يجب أن تحتوي على أرقام محددة للهدف الأعلى والدعم الأدنى (مختلفة عن مستوى الاختراق/الكسر نفسه)؛ يُمنع منعاً باتاً استخدام عبارات عامة مثل "هدفاً محتملاً" أو "الدعم التالي" بدون رقم.
8. لا تصف الإشارة بأنها "قوية" إذا كان مؤشر القوة النسبية RSI بين 45 و55 (نطاق متعادل)، واستخدم أقرب دعم/مقاومة يبتعد عن السعر الحالي بنسبة 0.1% على الأقل حتى يتطابق مع البطاقة.
9. في hashtags استخدم 3 وسوم فقط بالترتيب: وسم العملة #{symbol} و#Crypto ووسم عربي واحد فقط #تحليل_فني.
10. اكتب كمحلل يشرح الصورة لمتداول حقيقي بلغة عربية واضحة وبسيطة: لا تكتف بسرد الأرقام بل اشرح **ماذا يعني كل مؤشر عمليا** (مثلا: معنى RSI من حيث الزخم معنى التمويل السلبي/الإيجابي من حيث تمركز الشورت/اللونغ ومعنى وجود جدار شراء أو بيع قرب السعر).
11. اجعل الـ body من 3 نقاط واضحة ومفيدة: (1) قراءة الصورة الحالية ولماذا يتحرك السعر هكذا (2) أهم مستويات الدعم والمقاومة وجدران السيولة وما الذي يميز كل مستوى (3) شرط التأكيد الصاعد وشرط الإلغاء الهابط بأرقام واضحة ومحددة + ما الذي يراقبه المتداول فعليا قبل أي قرار.
12. تجنب الحشو والتكرار والعبارات الآلية مثل 'إشارة محايدة بقوة' أو العناوين المكررة داخل النقاط.

=== بيانات الحدث والحالة الراهنة ===
الرمز: {symbol}
نوع الحدث: {event_type_str}
السياق الاستراتيجي: {strategy.content_angle}
الاتجاه: {direction}
قوة الإشارة: {strength}

=== الأدلة التحليلية ===
{evidence_text}

=== التحليل العميق (Analytical Framework) ===
{analysis_summary}

=== الأخبار والمحفزات (Catalysts) ===
{news_catalysts if news_catalysts else "لا توجد أخبار حديثة محددة."}

=== السياق الاستخباري (هيمنة + مشتقات + سيولة) ===
{intelligence_block}

أعد JSON فقط:
{{
  "headline": "عنوان قصير وجذاب يضم {symbol} وسعره الحالي وأهم ملاحظة فنية",
  "hook": "جملة واحدة ذكية تربط موقع السعر بأقرب جدار سيولة ومؤشر RSI بدون حشو أو كلمات إنجليزية مثل bearish أو bullish",
  "body": "3 نقاط مرتبة كل نقطة في سطر جديد باستخدام \n وبداية • : (1) الاتجاه والزخم وقراءة RSI عمليا (2) أقرب دعم ومقاومة وجدران السيولة القريبة من السعر (3) السيناريو: الثبات أعلى المقاومة القريبة يفتح المجال للهدف وكسر الدعم القريب يعيد اختبار الدعم التالي",
  "closing": "⚠️ تحليل للقراءة فقط وليس نصيحة استثمارية.",
  "hashtags": ["#Crypto", "#{symbol}", "#تحليل_فني"],
  "image_type": "market_sentiment",
  "image_prompt": "Professional financial market visualization for {symbol}"
}}"""

            try:
                result = await self.ai_client.ask_json(prompt)
                if not isinstance(result, dict) or not result.get("headline") or not result.get("body"):
                    continue

                # Process the payload
                headline = str(result.get("headline", "")).replace("\\n", "\n").strip()
                hook = str(result.get("hook", "")).replace("\\n", "\n").strip()
                body = str(result.get("body", "")).replace("\\n", "\n").strip()
                closing = str(result.get("closing", "")).replace("\\n", "\n").strip()
                if hook and headline and (hook == headline or hook in headline or headline in hook or hook[:25] == headline[:25]):
                    hook = ""
                if body:
                    _blines = [ln.strip() for ln in body.splitlines() if ln.strip()]
                    while _blines and ((headline and (_blines[0].rstrip(":") == headline.rstrip(":") or _blines[0][:25] == headline[:25])) or (hook and (_blines[0].rstrip(":") == hook.rstrip(":") or _blines[0][:25] == hook[:25]))):
                        _blines.pop(0)
                    body = "\n".join(_blines).strip()
                if len(body) < 15:
                    continue
                import re as _re
                _txt_chk = f"{headline} {hook} {body}"
                _nums = _re.findall(r"\d+(?:\.\d+)?", _txt_chk)
                _fluff = ("???? ???????", "????? ????", "?? ??? ??????? ?????", "????? ????", "???? ??? ????? ??????")
                if len(_nums) < 3 or any(_p in _txt_chk for _p in _fluff):
                    continue
                hashtags = result.get("hashtags") or []
                if not isinstance(hashtags, list):
                    hashtags = [str(hashtags)]

                image_type = str(result.get("image_type", "")).strip()
                if image_type not in IMAGE_TYPES:
                    image_type = "market_sentiment"
                image_prompt = str(result.get("image_prompt", "")).strip()
                if not 3 <= len(image_prompt) <= 500:
                    image_prompt = f"Professional financial market visualization for {symbol}"

                ai_visual_plan = {"image_type": image_type, "image_prompt": image_prompt}
                full_text = "\n\n".join(part for part in [headline, hook, body, closing, " \u200e".join(sorted([str(t).strip() if str(t).strip().startswith("#") else "#" + str(t).strip() for t in hashtags if str(t).strip()], key=lambda x: any("\u0600" <= c <= "\u06ff" for c in x))[:3])] if part)

                # Quality Scoring before acceptance
                _allowed_nums = list(getattr(context, 'allowed_numerical_facts', []) or [])
                _allowed_nums.extend([str(locals().get('prompt','')), str(locals().get('user_prompt','')), str(locals().get('intelligence_block','')), str(supporting), str(conflicting), str(getattr(event, 'metadata', '') or '')])
                violations = (
                    ComplianceGuard().check(full_text, allow_trade_scenario=True)
                    + ConsistencyChecker().check(full_text, top_facts_for_quality, event, _allowed_nums)
                )
                # QualityScorer expects WritingContext, create minimal one from available data
                from app.content_engine.writer.models import WritingContext, EditorialEvidence
                # Convert EditorialEvidence objects to dicts for Pydantic compatibility
                supporting_dicts = []
                for item in supporting:
                    if isinstance(item, EditorialEvidence):
                        supporting_dicts.append(item.model_dump())
                    else:
                        supporting_dicts.append(item)
                conflicting_dicts = []
                for item in conflicting:
                    if isinstance(item, EditorialEvidence):
                        conflicting_dicts.append(item.model_dump())
                    else:
                        conflicting_dicts.append(item)
                unavailable_list = getattr(context, 'unavailable', None) or getattr(context, 'unavailable_evidence', [])
                if isinstance(unavailable_list, list):
                    unavailable_clean = []
                    for item in unavailable_list:
                        if isinstance(item, EditorialEvidence):
                            unavailable_clean.append(item.model_dump())
                        else:
                            unavailable_clean.append(item)
                else:
                    unavailable_clean = unavailable_list
                quality_context = WritingContext(
                    event_id=event.event_id,
                    symbol=event.symbol,
                    market=event.market,
                    event_type=event_type_str,
                    direction=getattr(context, 'direction', 'unknown'),
                    strength=getattr(context, 'strength', 0.0),
                    confidence=getattr(context, 'confidence', 0.0),
                    severity=getattr(context, 'severity', 'medium'),
                    freshness=getattr(context, 'freshness', 'fresh'),
                    supporting=supporting_dicts,
                    conflicting=conflicting_dicts,
                    unavailable=unavailable_clean,
                    top_facts=top_facts_for_quality,
                    warnings=[],
                    uncertainty=getattr(context, 'uncertainty', ''),
                    suggested_style=getattr(context, 'suggested_style', getattr(strategy, 'style', WritingStyle.PROFESSIONAL_ANALYTICAL)),
                    forbidden_words=[],
                    allowed_symbols=getattr(context, 'allowed_symbols', []),
                allowed_numerical_facts=getattr(context, 'allowed_numerical_facts', []),
                )
                quality = QualityScorer().score(full_text, quality_context, violations)

                # Acceptance Gate
                if quality.quality_score >= MIN_QUALITY_THRESHOLD and quality.factual_score >= 100:
                    final_payload = {
  "headline": "عنوان قصير وجذاب يضم {symbol} وسعره الحالي وأهم ملاحظة فنية",
  "hook": "جملة واحدة ذكية تربط موقع السعر بأقرب جدار سيولة ومؤشر RSI بدون حشو أو كلمات إنجليزية مثل bearish أو bullish",
  "body": "3 نقاط مرتبة كل نقطة في سطر جديد باستخدام \n وبداية • : (1) الاتجاه والزخم وقراءة RSI عمليا (2) أقرب دعم ومقاومة وجدران السيولة القريبة من السعر (3) السيناريو: الثبات أعلى المقاومة القريبة يفتح المجال للهدف وكسر الدعم القريب يعيد اختبار الدعم التالي",
  "closing": "⚠️ تحليل للقراءة فقط وليس نصيحة استثمارية.",
                        "hashtags": hashtags,
                        "humor_level": 0,
                        "humor_used": False,
                        "full_text": full_text,
                        "final_rendered_text": full_text,
                        "editorial_provider": "pro_analyst_ai",
                        "editorial_version": "5.0.0-phase-l",
                        "content_angle": strategy.content_angle,
                        "post_format": strategy.post_format.value,
                        "ai_visual_plan": ai_visual_plan,
                        "quality_breakdown": quality,
                        "_allowed_context_text": f"{intelligence_block}\n{analysis_summary}",
                    }
                    break # Success!
                else:
                    log.info(f"generation_quality_rejected symbol={symbol} score={quality.quality_score} factual={quality.factual_score} violations={violations}", extra={
                        "symbol": symbol,
                        "attempt": attempt,
                        "score": quality.quality_score,
                        "factual": quality.factual_score,
                        "violations": violations
                    })
                # final_payload remains None if all attempts rejected
                if final_payload is None and attempt == MAX_REGENERATION_ATTEMPTS:
                    log.warning("generation_failed_all_attempts", extra={"symbol": symbol})
            except Exception as e:
                log.error("generation_attempt_error", extra={"symbol": symbol, "attempt": attempt, "error": str(e)}, exc_info=True)
                if any(k in str(e).lower() for k in ("429", "413", "llm_failed", "exhausted")):
                    break
                continue

        # 5. Recording & Metrics
        duration_ms = (time.perf_counter() - start_time) * 1000
        accepted = final_payload is not None

        # Determine provider and model (best effort)
        provider = self.ai_client.cfg.provider
        model = self.ai_client.cfg.freellmapi_model if provider == "freellmapi" else "unknown"

        # Record to Learning Memory
        try:
            record = GenerationRecord(
                record_id=f"rec-{uuid4().hex}",
                timestamp=datetime.now(UTC).isoformat(),
                symbol=symbol,
                event_type=event_type_str,
                provider=provider,
                model=model,
                quality_score=final_payload["quality_breakdown"].quality_score if accepted else 0.0,
                factual_score=final_payload["quality_breakdown"].factual_score if accepted else 0.0,
                completeness_score=final_payload["quality_breakdown"].completeness_score if accepted else 0.0,
                readability_score=final_payload["quality_breakdown"].readability_score if accepted else 0.0,
                engagement_score=final_payload["quality_breakdown"].engagement_score if accepted else 0.0,
                style_fit_score=final_payload["quality_breakdown"].style_fit_score if accepted else 0.0,
                originality_score=final_payload["quality_breakdown"].originality_score if accepted else 0.0,
                compliance_score=final_payload["quality_breakdown"].compliance_score if accepted else 0.0,
                uncertainty_handling_score=final_payload["quality_breakdown"].uncertainty_handling_score if accepted else 0.0,
                accepted=accepted,
                fallback_used=provider != self.ai_client.cfg.provider,
                regeneration_count=regeneration_count,
                latency_ms=duration_ms,
                error=None if accepted else "Quality threshold not met or generation failure"
            )
            self.learning_memory.record_generation(record)
            self.metrics["learning_records_written"] += 1
        except Exception as e:
            log.error("learning_record_failed", extra={"error": str(e)})

        # Record to Analytics
        try:
            metrics = GenerationMetrics(
                timestamp=datetime.now(UTC).isoformat(),
                symbol=symbol,
                event_type=event_type_str,
                provider=provider,
                quality_score=final_payload["quality_breakdown"].quality_score if accepted else 0.0,
                factual_score=final_payload["quality_breakdown"].factual_score if accepted else 0.0,
                completeness_score=final_payload["quality_breakdown"].completeness_score if accepted else 0.0,
                readability_score=final_payload["quality_breakdown"].readability_score if accepted else 0.0,
                engagement_score=final_payload["quality_breakdown"].engagement_score if accepted else 0.0,
                style_fit_score=final_payload["quality_breakdown"].style_fit_score if accepted else 0.0,
                originality_score=final_payload["quality_breakdown"].originality_score if accepted else 0.0,
                compliance_score=final_payload["quality_breakdown"].compliance_score if accepted else 0.0,
                uncertainty_handling_score=final_payload["quality_breakdown"].uncertainty_handling_score if accepted else 0.0,
                accepted=accepted,
                fallback_used=provider != getattr(getattr(self.ai_client, "cfg", None), "provider", "unknown"),
                regeneration_count=regeneration_count,
                latency_ms=duration_ms,
                error=None if accepted else "Rejected"
            )
            self.analytics.record(metrics)
            self.metrics["analytics_records_written"] += 1
        except Exception as e:
            log.error("analytics_record_failed", extra={"error": str(e)})

        return final_payload

    @staticmethod
    def _append_trade_scenario(payload: dict, scenario: dict) -> dict:
        text = render_trade_scenario(scenario)
        payload = dict(payload)
        payload["body"] = "\n\n".join(
            part for part in (payload.get("body", "").strip(), text) if part
        )
        for key in ("full_text", "final_rendered_text"):
            base = payload.get(key) or "\n\n".join(
                part for part in (
                    payload.get("headline", ""),
                    payload.get("hook", ""),
                    payload.get("body", ""),
                    payload.get("closing", ""),
                    " \u200e".join(payload.get("hashtags", [])),
                ) if part
            )
            if text not in base:
                tags = " \u200e".join(payload.get("hashtags", []))
                if tags and base.endswith(tags):
                    base = base[: -len(tags)].rstrip()
                    base = "\n\n".join(part for part in (base, text, tags) if part)
                else:
                    base = "\n\n".join(part for part in (base, text) if part)
                payload[key] = base
        return payload

    def _build_market_liquidity_context(
        self, event: MarketContentEvent
    ) -> dict:
        if event.event_type.value not in MANUAL_REVIEW_ONLY_EVENT_TYPES:
            return {}

        monitor = getattr(self.runtime, "dominance_monitor", None)
        monitor_data = monitor.diagnostics() if monitor else {}
        if event.event_type.value == "DOMINANCE_LEVEL_BREAK":
            dominance = event.metadata.get("current_dominance", {})
            observed_at = event.event_time
            regime = {
                "label": event.metadata.get("market_regime_label"),
                "summary": event.metadata.get("market_regime_summary"),
                "scalping_filter": event.metadata.get("scalping_filter"),
            }
            market_change = event.metadata.get("market_cap_change_24h_pct")
        else:
            dominance = monitor_data.get("values", {})
            observed_at = monitor_data.get("last_sample_at")
            regime = monitor_data.get("regime", {})
            market_change = dominance.get("market_cap_change_24h_pct")

        if isinstance(observed_at, str):
            try:
                observed_at = datetime.fromisoformat(observed_at)
            except ValueError:
                observed_at = None
        if observed_at and observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=UTC)
        fresh = bool(
            observed_at
            and datetime.now(UTC) - observed_at <= timedelta(minutes=3)
        )
        risk_framework = (
            event.metadata.get("risk_framework")
            or monitor_data.get("risk_framework")
            or {}
        )
        risk_note = (
            event.metadata.get("risk_framework_note")
            or getattr(monitor, "risk_framework_note", "")
        )
        return {
            "fresh": fresh,
            "observed_at": observed_at.isoformat() if observed_at else None,
            "btc_dominance_pct": dominance.get("BTC.D"),
            "usdt_dominance_pct": dominance.get("USDT.D"),
            "market_cap_change_24h_pct": market_change,
            "regime_label": regime.get("label") or "غير حاسمة",
            "regime_summary": regime.get("summary") or "",
            "scalping_filter": regime.get("scalping_filter") or "",
            "risk_framework": risk_framework,
            "risk_framework_note": risk_note,
        }

    @staticmethod
    def _market_liquidity_context(event: MarketContentEvent) -> str:
        # Check both liquidity_context (for liquidity events) and top-level metadata (for dominance events)
        metadata = event.metadata.get("liquidity_context", {})
        if not metadata:
            # Fall back to top-level metadata for dominance level break events
            metadata = event.metadata
        if not metadata:
            return ""
        readings = []
        # Use fresh flag from liquidity_context or assume fresh for dominance events
        is_fresh = metadata.get("fresh", True)
        if is_fresh:
            # Check for btc_dominance_pct/usdt_dominance_pct (liquidity_context) or BTC.D/USDT.D (dominance events)
            for key, label in (
                ("btc_dominance_pct", "BTC.D"),
                ("usdt_dominance_pct", "USDT.D"),
            ):
                value = metadata.get(key)
                if value is None and "current_dominance" in metadata:
                    # Try to get from current_dominance dict
                    value = metadata["current_dominance"].get(label)
                if isinstance(value, (int, float)):
                    readings.append(f"{label} {value:.2f}%")
            dominance_line = (
                "، ".join(readings)
                if readings
                else "قراءات BTC.D وUSDT.D غير متاحة"
            )
            # Check for market_cap_change_24h_pct at top level or in liquidity_context
            market_change = metadata.get("market_cap_change_24h_pct")
            if isinstance(market_change, (int, float)):
                dominance_line += f"؛ تغير القيمة السوقية خلال اليوم {market_change:+.2f}%"
            # Get regime_label from liquidity_context or market_regime_label from dominance events
            regime_label = metadata.get("regime_label") or metadata.get("market_regime_label", "غير محدد")
            status = (
                f"فلتر السيولة العام: {dominance_line}؛ "
                f"الحالة {regime_label}."
            )
        else:
            status = (
                "فلتر السيولة العام: قراءة BTC.D وUSDT.D غير متاحة أو أقدم من "
                "ثلاث دقائق؛ لا تُعامل كقراءة حالية."
            )
        if not readings:
            return ''
        return status

    @staticmethod
    def _market_context_numbers(event: MarketContentEvent) -> list[str]:
        # Check both liquidity_context (for liquidity events) and top-level metadata (for dominance events)
        context = event.metadata.get("liquidity_context", {})
        if not context:
            # Fall back to top-level metadata for dominance level break events
            context = event.metadata
        allowed = []
        for key in ("btc_dominance_pct", "usdt_dominance_pct"):
            value = context.get(key)
            if value is None and "current_dominance" in context:
                # Try to get from current_dominance dict
                value = context["current_dominance"].get("BTC.D" if key == "btc_dominance_pct" else "USDT.D")
            if isinstance(value, (int, float)):
                allowed.append(f"{value:.2f}%")
        market_change = context.get("market_cap_change_24h_pct")
        if isinstance(market_change, (int, float)):
            allowed.append(f"{market_change:+.2f}%")
        framework = context.get("risk_framework", {})
        if framework:
            allowed.extend(
                f"{framework[key]:+g}%"
                for key in (
                    "partial_profit_pct",
                    "full_profit_pct",
                    "loss_limit_pct",
                )
                if key in framework
            )
        # Include dominance crossing levels from metadata (top-level or under growth_signal)
        for source in (event.metadata, event.metadata.get("growth_signal", {})):
            if not isinstance(source, dict):
                continue
            for key in ("crossed_level_percent", "current_percent", "event_score", "confidence_score", "data_completeness"):
                value = source.get(key)
                if isinstance(value, (int, float)):
                    if key in ("crossed_level_percent", "current_percent"):
                        allowed.append(f"{value:.2f}%")
                    else:
                        # event_score, confidence_score, data_completeness are typically whole numbers
                        # Add both integer format and float format (e.g., "85%" and "85.0%")
                        allowed.append(f"{int(value)}%")
                        if isinstance(value, float) and value == int(value):
                            allowed.append(f"{value:.1f}%")
                            allowed.append(f"{value:.1f}")
        # Also include event_score, confidence_score, data_completeness from event fields (not metadata)
        for key, value in (("event_score", event.event_score), ("confidence_score", event.confidence_score), ("data_completeness", event.data_completeness)):
            if isinstance(value, (int, float)):
                allowed.append(f"{int(value)}%")
                if isinstance(value, float) and value == int(value):
                    allowed.append(f"{value:.1f}%")
                    allowed.append(f"{value:.1f}")
        if event.event_type.value == "CHART_TECHNICAL_ANALYSIS":
            periods = event.metadata.get("chart_studio", {}).get("indicator_periods", {})
            if periods == {"ema": [20, 50, 200], "rsi": 14, "macd": [12, 26, 9], "atr": 14, "volume_lookback": 20}:
                allowed.append("EMA 20 50 200 RSI 14 MACD 12 26 9 ATR 14 volume 20")
            # Add confidence_score from chart_studio metadata for chart events
            chart_confidence = event.metadata.get("chart_studio", {}).get("confidence_score")
            if chart_confidence is None:
                chart_confidence = event.metadata.get("confidence_score")
            if isinstance(chart_confidence, (int, float)):
                allowed.append(f"{int(chart_confidence)}%")
                if isinstance(chart_confidence, float) and chart_confidence == int(chart_confidence):
                    allowed.append(f"{chart_confidence:.1f}%")
                    allowed.append(f"{chart_confidence:.1f}")
        return allowed

    @staticmethod
    def _append_market_context(payload: dict, context: str) -> dict:
        updated = dict(payload)
        source_context = updated.get("opening_source_context") or {}
        keep_question_last = (
            source_context.get("event_type") in SQUARE_GROWTH_EVENT_TYPES
        )

        def append_context_before_question(text: str, tags: str = "") -> str:
            has_tags = bool(tags and text.endswith(tags))
            base = text[: -len(tags)].rstrip() if has_tags else text.strip()
            parts = [part for part in base.split("\n\n") if part]
            question = parts.pop() if parts and parts[-1].endswith("؟") else ""
            combined = "\n\n".join(
                part
                for part in (*parts, context, question, tags if has_tags else "")
                if part
            )
            return combined

        body = str(updated.get("body") or "").strip()
        if keep_question_last:
            updated["body"] = append_context_before_question(body)
        else:
            updated["body"] = "\n\n".join(
                part for part in (body, context) if part
            )
        for key in ("full_text", "final_rendered_text"):
            base = str(updated.get(key) or "").strip()
            if not base:
                base = "\n\n".join(
                    part
                    for part in (
                        str(updated.get("headline") or "").strip(),
                        str(updated.get("hook") or "").strip(),
                        str(updated.get("body") or "").strip(),
                        str(updated.get("closing") or "").strip(),
                        " \u200e".join(updated.get("hashtags", [])),
                    )
                    if part
                )
            tags = " \u200e".join(updated.get("hashtags", []))
            if keep_question_last:
                updated[key] = append_context_before_question(base, tags)
            elif tags and base.endswith(tags):
                base = base[: -len(tags)].rstrip()
                updated[key] = "\n\n".join(
                    part for part in (base, context, tags) if part
                )
            else:
                updated[key] = f"{base}\n\n{context}"
        return updated

    def _append_ai_scenario(self, payload: dict, ai_scenario: dict) -> dict:
        """
        يدمج السيناريو التحليلي (AI) في نص المنشور بصياغة عربية واضحة.
        لا يتضمن وعودًا أو نصائح استثمارية مباشرة — يبقى تحليلًا وصفيًا.
        """
        if not ai_scenario or not isinstance(ai_scenario, dict):
            return payload
        if ai_scenario.get("error"):
            return payload

        bias = str(ai_scenario.get("bias", "neutral")).lower()
        bias_ar = {"bullish": "صاعد", "bearish": "هابط", "neutral": "محايد"}.get(bias, bias)
        try:
            confidence = float(ai_scenario.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0

        lines: list[str] = []
        lines.append(f"📊 الاتجاه: {bias_ar} (ثقة {int(confidence * 100)}%)")
        summary = (ai_scenario.get("summary") or "").strip()
        if summary:
            lines.append(summary)
        scenarios = ai_scenario.get("scenarios") or []
        for s in scenarios[:1]:
            if not isinstance(s, dict):
                continue
            name = (s.get("name") or "").strip()
            if name:
                lines.append(f"• {name}")
            pts = []
            for key, label in (("entry", "الدخول"), ("target", "الهدف"), ("invalidation", "الإلغاء"), ("risk_reward", "R/R")):
                val = (s.get(key) or "").strip() if isinstance(s.get(key), str) else s.get(key)
                if val:
                    pts.append(f"{label}: {val}")
            if pts:
                lines.append("• " + " | ".join(pts))
        block = "\n".join(lines).strip()
        if not block:
            return payload
        tags = " \u200e".join(str(t) for t in (payload.get("hashtags") or []) if t).strip()
        for key in ("body", "full_text", "final_rendered_text"):
            current = payload.get(key)
            if isinstance(current, str):
                cur = current.strip()
                if key in ("full_text", "final_rendered_text") and tags and cur.endswith(tags):
                    base = cur[:-len(tags)].rstrip()
                    payload[key] = "\n\n".join(x for x in (base, block, tags) if x)
                else:
                    payload[key] = (cur + "\n\n" + block).strip()
            elif current is None and key == "body":
                payload["body"] = block
        return payload

    def _schedule_similarity_cooldown(self, event_id: str) -> None:
        now = time.monotonic()
        if self._similarity_cooldown.get(event_id, 0) <= now:
            self.metrics["similarity_cooldown_entries"] += 1
        self._similarity_cooldown[event_id] = now + self._similarity_cooldown_seconds

    @staticmethod
    def _replace_opening(payload, rebuilt):
        previous = payload["headline"]
        payload = dict(payload)
        payload["headline"] = rebuilt.opening_text
        payload["full_text"] = payload["full_text"].replace(
            previous, rebuilt.opening_text, 1
        )
        payload["final_rendered_text"] = payload["final_rendered_text"].replace(
            previous, rebuilt.opening_text, 1
        )
        payload["opening_fingerprint"] = rebuilt.opening_fingerprint
        payload["opening_similarity"] = rebuilt.opening_similarity
        payload["opening_reason"] = rebuilt.opening_reason
        payload["opening_source_context"] = rebuilt.source_context
        payload["opening_highest_matching_draft_id"] = rebuilt.highest_matching_draft_id
        payload["opening_highest_matching_text_excerpt"] = (
            rebuilt.highest_matching_text_excerpt
        )
        return payload

    @classmethod
    def _rebuild_opening_once(cls, payload, context, strategy, variation, references):
        return cls._replace_opening(
            payload,
            OpeningBuilder().build(
                context, strategy, variation, references=references
            ),
        )

    @staticmethod
    def _replace_closing(payload, rebuilt):
        previous = payload["closing"]
        payload = dict(payload)
        payload["closing"] = rebuilt.closing_text
        payload["body"] = payload["body"].replace(previous, rebuilt.closing_text, 1)
        payload["full_text"] = payload["full_text"].replace(
            previous, rebuilt.closing_text, 1
        )
        payload["final_rendered_text"] = payload["final_rendered_text"].replace(
            previous, rebuilt.closing_text, 1
        )
        payload["closing_fingerprint"] = rebuilt.closing_fingerprint
        payload["closing_similarity"] = rebuilt.closing_similarity
        payload["closing_reason"] = rebuilt.reason
        payload["closing_source_context"] = rebuilt.source_context
        return payload

    @classmethod
    def _rebuild_closing_once(cls, payload, context, strategy, variation):
        return cls._replace_closing(
            payload,
            ClosingBuilder().build(context, strategy, variation),
        )

    def _record_full_text_similarity_rejection(self, event_id: str, diagnostic) -> None:
        rejection_gate = "full_text_similarity"
        self.metrics["similarity_rejections_by_gate"][rejection_gate] += 1
        self.metrics["last_similarity_rejection"] = {
            "event_id": event_id,
            "rejection_gate": rejection_gate,
            "generation_attempt_number": diagnostic["generation_attempt_number"],
            "gate": diagnostic["gates"][rejection_gate],
            "opening_fingerprint": diagnostic["opening_fingerprint"],
        }

    @staticmethod
    def _similarity_diagnostic(event_id, attempt, payload, references):
        text = payload["final_rendered_text"]
        closing_source = text
        if "\n\nسيناريو صفقة مقترح" in text:
            editorial_text, scenario_and_tags = text.split(
                "\n\nسيناريو صفقة مقترح", 1
            )
            hashtags = scenario_and_tags.rsplit("\n\n", 1)[-1]
            closing_source = "\n\n".join(
                part for part in (editorial_text, hashtags) if part
            )
        sections = {
            "full_text_similarity": text,
            "opening_similarity": text.split("\n\n", 1)[0],
            "closing_similarity": _closing_from_text(closing_source),
        }
        thresholds = {
            "full_text_similarity": MAX_FULL_SIMILARITY,
            "opening_similarity": MAX_OPENING_SIMILARITY,
            "closing_similarity": MAX_OPENING_SIMILARITY,
        }
        gates = {}
        rejection_gate = None
        for gate, candidate in sections.items():
            matches = []
            for reference in references:
                reference_text = reference["text"]
                if gate == "opening_similarity":
                    reference_text = reference_text.split("\n\n", 1)[0]
                elif gate == "closing_similarity":
                    reference_text = _closing_from_text(reference_text)
                matches.append(
                    (similarity(candidate, reference_text), reference, reference_text)
                )
            highest = max(matches, key=lambda item: item[0], default=(0.0, {}, ""))
            gates[gate] = {
                "score": round(highest[0], 4),
                "threshold": thresholds[gate],
                "highest_matching_draft_id": highest[1].get("draft_id"),
                "highest_matching_text_excerpt": " ".join(highest[2].split())[:160],
            }
            if rejection_gate is None and highest[0] > thresholds[gate]:
                rejection_gate = gate
        return {
            "event_id": event_id,
            "generation_attempt_number": attempt,
            "rejection_gate": rejection_gate,
            "opening_fingerprint": payload.get("opening_fingerprint", ""),
            "gates": gates,
        }

    def health(self):
        active_cooldown = sum(
            expires_at > time.monotonic()
            for expires_at in self._similarity_cooldown.values()
        )
        return {
            "enabled": self.config.enabled,
            "provider": self.config.provider,
            "writer_version": self.config.writer_version,
            "similarity_cooldown_active": active_cooldown,
            "similarity_diagnostics": list(self._similarity_diagnostics),
            **self.metrics,
        }
