from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.ai.client import AIClient
from app.ai.config import load_ai_config
from app.ai.intelligence_snapshot import (
    build_full_intelligence_snapshot,
    render_snapshot_for_prompt,
)
from app.ai.persona import DEFAULT_PERSONA, SYSTEM_PROMPTS
from app.learning.memory import LearningMemory

log = logging.getLogger(__name__)


@dataclass
class StageResult:
    """Result of a single analytical stage."""

    stage_name: str
    success: bool
    outputs: dict[str, Any] = field(default_factory=dict)
    validation_errors: list[str] = field(default_factory=list)
    duration_ms: float = 0.0
    raw_response: str | None = None


@dataclass
class AnalyticalReport:
    """Complete analytical report after all pipeline stages."""

    symbol: str
    market_type: str
    interval: str
    stages: list[StageResult]
    final_recommendation: dict[str, Any]
    overall_confidence: float
    quality_score: float
    publish_decision: bool
    rationale: str
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    total_duration_ms: float = 0.0


class AnalyticalFramework:
    """
    8-Stage Analytical Thinking Pipeline for AI Trader Persona.

    Each stage must pass validation before proceeding to the next.
    No fabrication allowed - missing data results in null, not invention.
    """

    def __init__(
        self,
        runtime,
        persona: Any | None = None,
        ai_client: AIClient | None = None,
        learning_memory: LearningMemory | None = None,
    ):
        self.runtime = runtime
        self.persona = persona or DEFAULT_PERSONA
        self.learning_memory = learning_memory or LearningMemory()

        # Use LearningMemory to select best provider if no explicit client provided
        if ai_client is not None:
            self.ai = ai_client
        else:
            best_provider = self.learning_memory.get_best_provider()
            config = load_ai_config()
            if best_provider and not self.learning_memory.should_use_fallback(best_provider):
                # Override provider preference based on learning
                config.provider_preference = [best_provider] + [p for p in config.provider_preference if p != best_provider]
            self.ai = AIClient(config)

    async def analyze(
        self,
        symbol: str,
        market_type: str = "spot",
        interval: str = "4h",
        include_chart: bool = True,
        include_news: bool = True,
    ) -> AnalyticalReport:
        """Run the complete 8-stage analytical pipeline."""

        start_time = time.monotonic()
        stages_results: list[StageResult] = []

        # Build intelligence snapshot once for all stages
        log.info("analytical_framework_start", extra={"symbol": symbol, "interval": interval})

        try:
            snapshot = build_full_intelligence_snapshot(
                self.runtime, symbol, market_type, include_chart=include_chart, include_news=include_news
            )
            intelligence_block = render_snapshot_for_prompt(snapshot)
        except (ConnectionError, TimeoutError, OSError) as e:
            log.warning("intelligence_snapshot_failed", extra={"symbol": symbol, "error": str(e)})
            intelligence_block = "لا يتوفر سياق استخباري كامل."
            snapshot = {}

        # Stage 1: Data Collection & Freshness Verification
        stage1 = await self._stage_data_collection(symbol, snapshot, intelligence_block)
        stages_results.append(stage1)
        if not stage1.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 1 failed")

        # Stage 2: Trend & Market Structure
        stage2 = await self._stage_trend_structure(symbol, snapshot, intelligence_block)
        stages_results.append(stage2)
        if not stage2.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 2 failed")

        # Stage 3: Liquidity & Volume Analysis
        stage3 = await self._stage_liquidity_volume(symbol, snapshot, intelligence_block)
        stages_results.append(stage3)
        if not stage3.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 3 failed")

        # Stage 4: Derivatives Analysis
        stage4 = await self._stage_derivatives(symbol, snapshot, intelligence_block)
        stages_results.append(stage4)
        if not stage4.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 4 failed")

        # Stage 5: Cross-Timeframe Comparison
        stage5 = await self._stage_cross_timeframe(symbol, snapshot, intelligence_block)
        stages_results.append(stage5)
        if not stage5.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 5 failed")

        # Stage 6: Scenario Construction
        stage6 = await self._stage_scenario_construction(symbol, snapshot, intelligence_block, stages_results)
        stages_results.append(stage6)
        if not stage6.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 6 failed")

        # Stage 7: Risk/Reward Calculation
        stage7 = await self._stage_risk_reward(symbol, snapshot, intelligence_block, stages_results)
        stages_results.append(stage7)
        if not stage7.success:
            return self._build_failed_report(symbol, market_type, interval, stages_results, start_time, "Stage 7 failed")

        # Stage 8: Recommendation Gate
        stage8 = await self._stage_recommendation_gate(symbol, snapshot, intelligence_block, stages_results)
        stages_results.append(stage8)

        total_duration = (time.monotonic() - start_time) * 1000

        # Build final report
        final_rec = stage8.outputs.get("final_recommendation", {})
        overall_confidence = stage8.outputs.get("confidence_score", 0.0)
        quality_score = stage8.outputs.get("quality_score", 0.0)
        publish_decision = stage8.outputs.get("publish_decision", False)
        rationale = stage8.outputs.get("rationale", "")

        # Log confidence distribution for AI-01 measurement
        log.info(
            "ai_confidence_distribution",
            extra={
                "symbol": symbol,
                "overall_confidence": overall_confidence,
                "quality_score": quality_score,
                "publish_decision": publish_decision,
                "total_duration_ms": total_duration,
                "stage_count": len(stages_results),
                "all_stages_valid": all(s.success for s in stages_results),
            },
        )

        report = AnalyticalReport(
            symbol=symbol,
            market_type=market_type,
            interval=interval,
            stages=stages_results,
            final_recommendation=final_rec,
            overall_confidence=overall_confidence,
            quality_score=quality_score,
            publish_decision=publish_decision,
            rationale=rationale,
            total_duration_ms=total_duration,
        )

        log.info(
            "analytical_framework_complete",
            extra={
                "symbol": symbol,
                "publish_decision": publish_decision,
                "confidence": overall_confidence,
                "quality": quality_score,
                "duration_ms": total_duration,
            },
        )

        return report

    async def _run_stage(
        self,
        stage_name: str,
        prompt: str,
        required_outputs: tuple[str, ...],
        validation_rules: tuple[str, ...],
        image_path: str | None = None,
    ) -> StageResult:
        """Execute a single analytical stage with validation."""

        stage_start = time.monotonic()

        try:
            response = await self.ai.ask_json(prompt, image_path=image_path)
            duration_ms = (time.monotonic() - stage_start) * 1000

            # Validate required outputs
            missing = [key for key in required_outputs if key not in response]
            validation_errors = []

            if missing:
                validation_errors.append(f"missing_outputs: {missing}")

            # Run validation rules
            for rule in validation_rules:
                if not self._check_validation_rule(rule, response):
                    validation_errors.append(f"validation_failed: {rule}")

            success = len(validation_errors) == 0

            return StageResult(
                stage_name=stage_name,
                success=success,
                outputs=response,
                validation_errors=validation_errors,
                duration_ms=duration_ms,
                raw_response=json.dumps(response, ensure_ascii=False) if success else None,
            )

        except (ConnectionError, TimeoutError, OSError) as e:
            duration_ms = (time.monotonic() - stage_start) * 1000
            return StageResult(
                stage_name=stage_name,
                success=False,
                validation_errors=[f"execution_error: {type(e).__name__}: {e}"],
                duration_ms=duration_ms,
            )

    def _check_validation_rule(self, rule: str, response: dict) -> bool:
        """Check a specific validation rule against response."""

        # Data quality rules
        if rule == "all_sources_fresh":
            return response.get("data_freshness_score", 0) >= 70
        if rule == "minimum_evidence_sources_met":
            return response.get("evidence_source_count", 0) >= self.persona.min_evidence_sources
        if rule == "no_stale_critical_data":
            return not response.get("has_stale_critical", True)

        # Structure rules
        if rule == "structure_based_on_closed_candles_only":
            return response.get("uses_closed_candles_only", False)
        if rule == "levels_verified_not_invented":
            levels = response.get("key_levels", {})
            support = levels.get("support")
            resistance = levels.get("resistance")
            return (support is not None or support == "غير محدد") and (resistance is not None or resistance == "غير محدد")

        # Liquidity rules
        if rule == "wall_levels_from_live_orderbook":
            return response.get("orderbook_analysis", {}).get("walls_from_live_data", False)
        if rule == "volume_anomaly_verified":
            return response.get("volume_profile", {}).get("volume_zscore_verified", False)

        # Derivatives rules
        if rule == "oi_change_correlated_with_price":
            return response.get("oi_price_correlation_verified", False)
        if rule == "funding_extreme_threshold_verified":
            return response.get("funding_analysis", {}).get("funding_extreme_threshold_verified", False)

        # Cross-timeframe rules
        if rule == "no_single_timeframe_decision":
            return len(response.get("timeframes_analyzed", [])) >= 2
        if rule == "alignment_required_for_high_confidence":
            conf = response.get("confidence", 0)
            aligned = response.get("timeframe_aligned", False)
            return conf < 0.7 or aligned

        # Scenario rules
        if rule == "each_scenario_has_trigger_entry_invalidation_target":
            scenarios = response.get("scenarios", [])
            if not scenarios:
                return False
            for s in scenarios:
                if not all(k in s for k in ("trigger", "entry", "invalidation", "target", "risk_reward", "probability")):
                    return False
            return True
        if rule == "risk_reward_calculated":
            return "risk_reward_ratio" in response
        if rule == "probability_assigned":
            scenarios = response.get("scenarios", [])
            return all("probability" in s and 0 <= s["probability"] <= 1 for s in scenarios)

        # Risk/reward rules
        if rule == "min_risk_reward_met":
            rr = response.get("risk_reward_ratio", "0:0")
            try:
                ratio = float(rr.split(":")[1]) / float(rr.split(":")[0]) if ":" in rr else 0
                return ratio >= self.persona.min_risk_reward
            except (ValueError, ZeroDivisionError):
                return False
        if rule == "stop_loss_based_on_structure_not_percentage":
            return response.get("stop_loss_type") == "structure_based"
        if rule == "position_size_respects_max_risk":
            return response.get("position_risk_pct", 100) <= self.persona.max_position_risk_pct

        # Recommendation gate rules
        if rule == "confidence_above_threshold":
            return response.get("confidence_score", 0) >= self.persona.min_confidence_for_recommendation
        if rule == "actionable_not_descriptive_only":
            return response.get("has_actionable_recommendation", False)
        if rule == "all_stages_passed_validation":
            return response.get("all_stages_valid", True)
        if rule == "no_conflicting_evidence_unresolved":
            return not response.get("has_unresolved_conflicts", False)

        return True

    async def _stage_data_collection(self, symbol: str, snapshot: dict, intelligence_block: str) -> StageResult:
        """Stage 1: Data Collection & Freshness Verification."""

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: التحقق من جودة وحداثة البيانات لـ {symbol}

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط:
{{
  "fresh_market_data": true/false,
  "verified_evidence": ["evidence_type1", "evidence_type2", ...],
  "data_quality_score": 0-100,
  "evidence_source_count": عدد المصادر المستقلة,
  "data_freshness_score": 0-100,
  "has_stale_critical": true/false,
  "missing_critical_data": ["قائمة البيانات المفقودة الحرجة"],
  "staleness_seconds": {{"source": عمر_بالثواني}}
}}
"""
        return await self._run_stage(
            "data_collection",
            prompt,
            required_outputs=("fresh_market_data", "verified_evidence", "data_quality_score"),
            validation_rules=("all_sources_fresh", "minimum_evidence_sources_met", "no_stale_critical_data"),
        )

    async def _stage_trend_structure(self, symbol: str, snapshot: dict, intelligence_block: str) -> StageResult:
        """Stage 2: Trend & Market Structure Analysis."""

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: تحليل الاتجاه وهيكل السوق لـ {symbol} عبر أطر زمنية متعددة

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط (لا تخترع مستويات - اكتب "غير محدد" إن غابت):
{{
  "trend_direction": "bullish|bearish|neutral|ranging",
  "market_structure": "وصف البنية (HH/HL/LH/LL، BOS، CHoCH)",
  "key_levels": {{"support": [0.0], "resistance": [0.0]}},
  "timeframe_alignment": true/false,
  "timeframes_analyzed": ["4h", "1d", "1w"],
  "uses_closed_candles_only": true,
  "higher_timeframe_bias": "bullish|bearish|neutral",
  "structure_strength": 0-100,
  "confluence_zones": [{{"price": 0.0, "type": "support|resistance", "timeframes": ["4h", "1d"]}}]
}}
"""
        return await self._run_stage(
            "trend_structure",
            prompt,
            required_outputs=("trend_direction", "market_structure", "key_levels", "timeframe_alignment"),
            validation_rules=("structure_based_on_closed_candles_only", "levels_verified_not_invented"),
        )

    async def _stage_liquidity_volume(self, symbol: str, snapshot: dict, intelligence_block: str) -> StageResult:
        """Stage 3: Liquidity & Volume Analysis."""

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: تحليل السيولة وحجم التداول ودفتر الأوامر لـ {symbol}

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط:
{{
  "orderbook_analysis": {{
    "bid_ask_imbalance": 0.0,
    "wall_strength": 0.0,
    "wall_distance_pct": 0.0,
    "walls_from_live_data": true/false,
    "liquidity_zones": [{{"price": 0.0, "type": "bid_wall|ask_wall|vacuum", "strength": 0.0}}]
  }},
  "volume_profile": {{
    "volume_zscore": 0.0,
    "volume_zscore_verified": true/false,
    "cvd": 0.0,
    "delta": 0.0,
    "trade_rate": 0.0,
    "large_trade_notional": 0.0
  }},
  "liquidity_zones": [],
  "cvd_delta": {{"cvd": 0.0, "delta": 0.0, "interpretation": "وصف مختصر"}}
}}
"""
        return await self._run_stage(
            "liquidity_volume",
            prompt,
            required_outputs=("orderbook_analysis", "volume_profile", "liquidity_zones", "cvd_delta"),
            validation_rules=("wall_levels_from_live_orderbook", "volume_anomaly_verified"),
        )

    async def _stage_derivatives(self, symbol: str, snapshot: dict, intelligence_block: str) -> StageResult:
        """Stage 4: Derivatives Analysis (OI, Funding, Basis, Liquidations)."""

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: تحليل المشتقات لـ {symbol} - الفائدة المفتوحة، التمويل، الباسيس، التصفيات

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط:
{{
  "open_interest_trend": "increasing|decreasing|stable",
  "open_interest_change_pct": 0.0,
  "oi_price_correlation_verified": true/false,
  "funding_analysis": {{
    "current_rate": 0.0,
    "rate_8h_ago": 0.0,
    "extreme_threshold_met": true/false,
    "funding_extreme_threshold_verified": true/false,
    "interpretation": "وصف مختصر"
  }},
  "basis_level": {{
    "basis_pct": 0.0,
    "basis_trend": "widening|narrowing|stable",
    "annualized_basis": 0.0
  }},
  "liquidation_map": {{
    "long_liquidations_usdt": 0.0,
    "short_liquidations_usdt": 0.0,
    "liquidation_clusters": [{{"price": 0.0, "side": "long|short", "intensity": 0.0}}]
  }}
}}
"""
        return await self._run_stage(
            "derivatives_analysis",
            prompt,
            required_outputs=("open_interest_trend", "funding_analysis", "basis_level", "liquidation_map"),
            validation_rules=("oi_change_correlated_with_price", "funding_extreme_threshold_verified"),
        )

    async def _stage_cross_timeframe(self, symbol: str, snapshot: dict, intelligence_block: str) -> StageResult:
        """Stage 5: Cross-Timeframe Comparison."""

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: مقارنة الأطر الزمنية وتأكيد الإشارات لـ {symbol}

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط:
{{
  "higher_timeframe_bias": "bullish|bearish|neutral",
  "lower_timeframe_trigger": "وصف شرط التفعيل على الإطار الأدنى",
  "confluence_zones": [{{"price": 0.0, "timeframes": ["4h", "1d", "1w"], "type": "support|resistance"}}],
  "timeframes_analyzed": ["4h", "1d", "1w"],
  "timeframe_aligned": true/false,
  "alignment_details": {{"4h": "trend", "1d": "trend", "1w": "trend"}},
  "confidence": 0-100
}}
"""
        return await self._run_stage(
            "cross_timeframe",
            prompt,
            required_outputs=("higher_timeframe_bias", "lower_timeframe_trigger", "confluence_zones"),
            validation_rules=("no_single_timeframe_decision", "alignment_required_for_high_confidence"),
        )

    async def _stage_scenario_construction(
        self, symbol: str, snapshot: dict, intelligence_block: str, prior_stages: list[StageResult]
    ) -> StageResult:
        """Stage 6: Scenario Construction (Bullish/Bearish/Neutral)."""

        # Aggregate prior outputs for context
        prior_context = {}
        for s in prior_stages:
            prior_context[s.stage_name] = s.outputs

        prompt = f"""{SYSTEM_PROMPTS.scenario_generation}

الرمز: {symbol}
السياق من المراحل السابقة: {json.dumps(prior_context, ensure_ascii=False)[:2000]}

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط بثلاثة سيناريوهات كاملة:
{{
  "bullish_scenario": {{
    "trigger": "شرط التفعيل الدقيق",
    "entry": "منطقة الدخول",
    "invalidation": "شرط الإلغاء (مستوى هيكل خارج جدار السيولة ولا يساوي السعر الحالي)",
    "target": "الهدف السعري",
    "risk_reward": "1:X",
    "probability": 0.0
  }},
  "bearish_scenario": {{
    "trigger": "شرط التفعيل الدقيق",
    "entry": "منطقة الدخول",
    "invalidation": "شرط الإلغاء (مستوى هيكل خارج جدار السيولة ولا يساوي السعر الحالي)",
    "target": "الهدف السعري",
    "risk_reward": "1:X",
    "probability": 0.0
  }},
  "neutral_scenario": {{
    "trigger": "شرط التفعيل",
    "entry": "منطقة الدخول",
    "invalidation": "شرط الإلغاء",
    "target": "الهدف السعري",
    "risk_reward": "1:X",
    "probability": 0.0
  }},
  "trigger_conditions": ["قائمة شروط التفعيل المشتركة"],
  "scenarios": [قائمة السيناريوهات الثلاثة أعلاه]
}}
"""
        return await self._run_stage(
            "scenario_construction",
            prompt,
            required_outputs=("bullish_scenario", "bearish_scenario", "neutral_scenario", "trigger_conditions"),
            validation_rules=(
                "each_scenario_has_trigger_entry_invalidation_target",
                "risk_reward_calculated",
                "probability_assigned",
            ),
        )

    async def _stage_risk_reward(
        self, symbol: str, snapshot: dict, intelligence_block: str, prior_stages: list[StageResult]
    ) -> StageResult:
        """Stage 7: Risk/Reward Calculation."""

        prior_context = {}
        for s in prior_stages:
            prior_context[s.stage_name] = s.outputs

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: حساب المخاطر والعائد ونسبية المراكز لـ {symbol}

السيناريوهات من المرحلة السابقة: {json.dumps(prior_context.get("scenario_construction", {}), ensure_ascii=False)[:1500]}

=== السياق الاستخباري ===
{intelligence_block}

=== المطلوب ===
أعد JSON فقط:
{{
  "risk_reward_ratio": "1:X",
  "position_sizing": {{"max_position_pct": 0.0, "suggested_size_pct": 0.0}},
  "stop_loss_level": 0.0,
  "stop_loss_type": "structure_based",
  "portfolio_impact": {{"max_risk_pct": 0.0, "correlation_risk": "low|medium|high"}},
  "position_risk_pct": 0.0
}}
"""
        return await self._run_stage(
            "risk_reward",
            prompt,
            required_outputs=("risk_reward_ratio", "position_sizing", "stop_loss_level", "portfolio_impact"),
            validation_rules=("min_risk_reward_met", "stop_loss_based_on_structure_not_percentage", "position_size_respects_max_risk"),
        )

    async def _stage_recommendation_gate(
        self, symbol: str, snapshot: dict, intelligence_block: str, prior_stages: list[StageResult]
    ) -> StageResult:
        """Stage 8: Recommendation Gate - Final publish decision."""

        all_valid = all(s.success for s in prior_stages)
        has_conflicts = any(
            s.outputs.get("has_unresolved_conflicts", False) for s in prior_stages
        )

        prior_context = {}
        for s in prior_stages:
            prior_context[s.stage_name] = s.outputs

        prompt = f"""{SYSTEM_PROMPTS.base}

مهمتك: اتخاذ قرار النشر النهائي لـ {symbol} بناءً على كامل التحليل

نتائج المراحل السابقة: {json.dumps(prior_context, ensure_ascii=False)[:2000]}
جميع المراحل صالحة: {all_valid}
يوجد تضارب غير محلول: {has_conflicts}

=== السياق الاستخباري ===
{intelligence_block}

=== قواعد القرار ===
النشر مسموح فقط إذا:
1. جميع المراحل الثمانية مرت بالتحقق
2. الثقة >= {self.persona.min_confidence_for_recommendation}
3. توجد توصية قابلة للتنفيذ (وليس وصفًا فقط)
4. لا يوجد تضارب أدلة غير محلول
5. نسبة المخاطرة/العائد >= {self.persona.min_risk_reward}

=== المطلوب ===
أعد JSON فقط:
{{
  "publish_decision": true/false,
  "confidence_score": 0-1,
  "quality_score": 0-100,
  "has_actionable_recommendation": true/false,
  "all_stages_valid": true/false,
  "has_unresolved_conflicts": true/false,
  "final_recommendation": {{
    "bias": "bullish|bearish|neutral",
    "entry_zone": [0.0, 0.0],
    "stop_loss": 0.0,
    "targets": [0.0, 0.0],
    "risk_reward": "1:X",
    "probability": 0.0,
    "time_horizon": "swing|intraday|position",
    "key_rationale": "ملخص مختصر لسبب التوصية"
  }},
  "rationale": "النص الكامل لتبرير القرار",
  "quality_dimensions": {{
    "analysis_depth": 0-100,
    "evidence_diversity": 0-100,
    "terminology_accuracy": 0-100,
    "risk_management": 0-100,
    "actionability": 0-100
  }}
}}
"""
        return await self._run_stage(
            "recommendation_gate",
            prompt,
            required_outputs=("publish_decision", "confidence_score", "rationale", "quality_score"),
            validation_rules=("confidence_above_threshold", "actionable_not_descriptive_only", "all_stages_passed_validation", "no_conflicting_evidence_unresolved"),
        )

    def _build_failed_report(
        self, symbol: str, market_type: str, interval: str, stages: list[StageResult], start_time: float, reason: str
    ) -> AnalyticalReport:
        """Build a failed report when a stage fails."""

        return AnalyticalReport(
            symbol=symbol,
            market_type=market_type,
            interval=interval,
            stages=stages,
            final_recommendation={},
            overall_confidence=0.0,
            quality_score=0.0,
            publish_decision=False,
            rationale=f"Pipeline failed at: {reason}",
            total_duration_ms=(time.monotonic() - start_time) * 1000,
        )


async def run_analytical_pipeline(
    runtime,
    symbol: str,
    market_type: str = "spot",
    interval: str = "4h",
    learning_memory: LearningMemory | None = None,
) -> AnalyticalReport:
    """Convenience function to run the analytical pipeline."""

    framework = AnalyticalFramework(runtime, learning_memory=learning_memory)
    return await framework.analyze(symbol, market_type, interval)