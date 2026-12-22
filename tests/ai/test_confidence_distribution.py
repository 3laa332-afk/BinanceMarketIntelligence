"""
AI-01: Confidence Distribution Test
Instrument AnalyticalFramework to log confidence scores for every analysis run.
Run 100+ cycles on saved market data and create histogram, mean/median/std, % below 0.6 threshold.
"""
from __future__ import annotations

import asyncio
import json
import logging
import statistics
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.ai.analytical_framework import AnalyticalFramework, AnalyticalReport
from app.ai.client import AIClient
from app.ai.persona import DEFAULT_PERSONA

# Configure logging to capture confidence distribution
logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "market_snapshots"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "ADAUSDT", "XRPUSDT", "DOGEUSDT"]


class MockAIClient(AIClient):
    """Mock AI client that returns deterministic responses for analytical framework stages."""

    def __init__(self):
        # Don't call parent __init__ since we don't need real config
        self.cfg = SimpleNamespace(enabled=True)
        self.call_count = 0
        self.responses = self._build_mock_responses()

    def _build_mock_responses(self) -> dict[str, dict]:
        """Build deterministic mock responses for each pipeline stage with all validation fields."""
        return {
            "data_collection": {
                "fresh_market_data": True,
                "verified_evidence": ["price", "volume", "orderbook", "derivatives", "news"],
                "data_quality_score": 85,
                "evidence_source_count": 5,
                "data_freshness_score": 90,
                "has_stale_critical": False,
                "missing_critical_data": [],
                "staleness_seconds": {"price": 1, "volume": 2, "orderbook": 5, "derivatives": 10},
            },
            "trend_structure": {
                "trend_direction": "bullish",
                "market_structure": "HH/HL with BOS at 97200",
                "key_levels": {"support": [96800.0, 95000.0], "resistance": [100000.0, 102000.0]},
                "timeframe_alignment": True,
                "timeframes_analyzed": ["4h", "1d", "1w"],
                "uses_closed_candles_only": True,
                "higher_timeframe_bias": "bullish",
                "structure_strength": 75,
                "confluence_zones": [{"price": 96800.0, "type": "support", "timeframes": ["4h", "1d"]}],
            },
            "liquidity_volume": {
                "orderbook_analysis": {
                    "bid_ask_imbalance": 0.12,
                    "wall_strength": 2.1,
                    "wall_distance_pct": 0.25,
                    "walls_from_live_data": True,
                    "liquidity_zones": [{"price": 98200.0, "type": "bid_wall", "strength": 2.1}],
                },
                "volume_profile": {
                    "volume_zscore": 1.2,
                    "volume_zscore_verified": True,
                    "cvd": 12000000.0,
                    "delta": 4500000.0,
                    "trade_rate": 85.0,
                    "large_trade_notional": 2500000.0,
                },
                "liquidity_zones": [],
                "cvd_delta": {"cvd": 12000000.0, "delta": 4500000.0, "interpretation": "Strong buying pressure"},
            },
            "derivatives_analysis": {
                "open_interest_trend": "increasing",
                "open_interest_change_pct": 2.1,
                "oi_price_correlation_verified": True,
                "funding_analysis": {
                    "current_rate": 0.012,
                    "rate_8h_ago": 0.010,
                    "extreme_threshold_met": False,
                    "funding_extreme_threshold_verified": True,
                    "interpretation": "Normal funding, slight bullish bias",
                },
                "basis_level": {
                    "basis_pct": 0.15,
                    "basis_trend": "stable",
                    "annualized_basis": 12.5,
                },
                "liquidation_map": {
                    "long_liquidations_usdt": 500000.0,
                    "short_liquidations_usdt": 750000.0,
                    "liquidation_clusters": [{"price": 95000.0, "side": "long", "intensity": 0.8}],
                },
            },
            "cross_timeframe": {
                "higher_timeframe_bias": "bullish",
                "lower_timeframe_trigger": "Break above 98700 with volume",
                "confluence_zones": [{"price": 96800.0, "timeframes": ["4h", "1d", "1w"], "type": "support"}],
                "timeframes_analyzed": ["4h", "1d", "1w"],
                "timeframe_aligned": True,
                "alignment_details": {"4h": "bullish", "1d": "bullish", "1w": "bullish"},
                "confidence": 80,
            },
            "scenario_construction": {
                "bullish_scenario": {"trigger": "Break and hold above 98700", "entry": "98700-99000", "invalidation": "Close below 96800", "target": "102000", "risk_reward": "1:3.5", "probability": 0.45},
                "bearish_scenario": {"trigger": "Break below 96800 with volume", "entry": "96500-96800", "invalidation": "Reclaim 98700", "target": "94000", "risk_reward": "1:2.5", "probability": 0.25},
                "neutral_scenario": {"trigger": "Range 96800-98700", "entry": "97500-98000", "invalidation": "Break of range", "target": "Range boundaries", "risk_reward": "1:1.5", "probability": 0.30},
                "trigger_conditions": ["Break above 98700 with volume", "Close below 96800", "Range breakout either direction"],
                "scenarios": [
                    {"bias": "bullish", "trigger": "Break and hold above 98700", "entry": "98700-99000", "invalidation": "Close below 96800", "target": "102000", "risk_reward": "1:3.5", "probability": 0.45},
                    {"bias": "bearish", "trigger": "Break below 96800 with volume", "entry": "96500-96800", "invalidation": "Reclaim 98700", "target": "94000", "risk_reward": "1:2.5", "probability": 0.25},
                    {"bias": "neutral", "trigger": "Range 96800-98700", "entry": "97500-98000", "invalidation": "Break of range", "target": "Range boundaries", "risk_reward": "1:1.5", "probability": 0.30},
                ],
                "risk_reward_ratio": "1:3.5",
            },
            "risk_reward": {
                "risk_reward_ratio": "1:3.5",
                "position_sizing": {"max_position_pct": 2.0, "suggested_size_pct": 1.5},
                "stop_loss_level": 96800.0,
                "stop_loss_type": "structure_based",
                "portfolio_impact": {"max_risk_pct": 2.0, "correlation_risk": "low"},
                "position_risk_pct": 1.5,
            },
            "recommendation_gate": {
                "publish_decision": True,
                "confidence_score": 0.72,
                "quality_score": 82.5,
                "has_actionable_recommendation": True,
                "all_stages_valid": True,
                "has_unresolved_conflicts": False,
                "final_recommendation": {
                    "bias": "bullish",
                    "entry_zone": [98700.0, 99000.0],
                    "stop_loss": 96800.0,
                    "targets": [100000.0, 102000.0],
                    "risk_reward": "1:3.5",
                    "probability": 0.45,
                    "time_horizon": "swing",
                    "key_rationale": "Multiple confluence factors: bullish structure, rising OI, positive funding, BTC dominance stable",
                },
                "rationale": "Strong bullish setup with 5/5 evidence sources, aligned timeframes, favorable risk/reward",
                "quality_dimensions": {
                    "analysis_depth": 85,
                    "evidence_diversity": 90,
                    "terminology_accuracy": 88,
                    "risk_management": 80,
                    "actionability": 75,
                },
            },
        }

    async def ask_json(self, prompt: str, *, image_path=None, priority=2) -> dict[str, Any]:
        """Return mock response based on stage detected in prompt."""
        self.call_count += 1

        # Determine which stage based on prompt content
        # Check for unique markers in the stage prompt structure
        # IMPORTANT: Order matters! More specific checks must come before general ones.
        # "اتخاذ قرار النشر النهائي" must come before "تحليل المشتقات" because the
        # recommendation_gate prompt includes prior stage outputs which contain "تحليل المشتقات"
        if "أعد JSON فقط بثلاثة سيناريوهات كاملة" in prompt:
            return self.responses["scenario_construction"]
        elif "السيناريوهات من المرحلة السابقة" in prompt:
            return self.responses["risk_reward"]
        elif "مقارنة الأطر الزمنية" in prompt:
            return self.responses["cross_timeframe"]
        elif "التحقق من جودة وحداثة البيانات" in prompt:
            return self.responses["data_collection"]
        elif "تحليل الاتجاه وهيكل السوق" in prompt:
            return self.responses["trend_structure"]
        elif "تحليل السيولة وحجم التداول" in prompt:
            return self.responses["liquidity_volume"]
        elif "اتخاذ قرار النشر النهائي" in prompt:
            return self.responses["recommendation_gate"]
        elif "تحليل المشتقات" in prompt:
            return self.responses["derivatives_analysis"]

        # Default fallback
        return {
            "fresh_market_data": True,
            "verified_evidence": ["price", "volume", "orderbook", "derivatives", "news"],
            "data_quality_score": 85,
            "evidence_source_count": 5,
            "data_freshness_score": 90,
            "has_stale_critical": False,
            "trend_direction": "bullish",
            "market_structure": "HH/HL",
            "key_levels": {"support": [90000.0], "resistance": [100000.0]},
            "timeframe_alignment": True,
            "timeframes_analyzed": ["4h", "1d", "1w"],
            "uses_closed_candles_only": True,
            "orderbook_analysis": {"walls_from_live_data": True},
            "volume_profile": {"volume_zscore_verified": True},
            "oi_price_correlation_verified": True,
            "funding_analysis": {"funding_extreme_threshold_verified": True},
            "higher_timeframe_bias": "bullish",
            "lower_timeframe_trigger": "Breakout",
            "confluence_zones": [{"price": 90000.0, "timeframes": ["4h", "1d"], "type": "support"}],
            "timeframe_aligned": True,
            "scenarios": [
                {"bias": "bullish", "trigger": "Break", "entry": "90", "invalidation": "85", "target": "100", "risk_reward": "1:3.5", "probability": 0.5}
            ],
            "risk_reward_ratio": "1:3.5",
            "stop_loss_level": 85.0,
            "stop_loss_type": "structure_based",
            "position_risk_pct": 1.5,
            "publish_decision": True,
            "confidence_score": 0.72,
            "quality_score": 82.5,
            "has_actionable_recommendation": True,
            "all_stages_valid": True,
            "has_unresolved_conflicts": False,
            "final_recommendation": {"bias": "bullish"},
            "rationale": "Strong bullish setup",
        }


def _load_market_snapshot(symbol: str) -> dict[str, Any]:
    """Load market snapshot from fixture file."""
    fixture_path = FIXTURES_DIR / f"{symbol.lower()}_4h.json"
    with open(fixture_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _build_test_runtime(snapshot: dict[str, Any]) -> SimpleNamespace:
    """Build a test runtime that serves the market snapshot data."""
    symbol = snapshot["symbol"]
    market = snapshot["market"]
    price = snapshot.get("price", 0)
    price_change = snapshot.get("price_change_pct", 0)
    quote_volume = snapshot.get("quote_volume", 0)
    delta = snapshot.get("orderbook_flow", {}).get("delta", 0)
    cvd = snapshot.get("orderbook_flow", {}).get("cvd", 0)
    spread_bps = snapshot.get("orderbook_flow", {}).get("spread_bps", 0)
    imbalance = snapshot.get("orderbook_flow", {}).get("imbalance", 0)
    volume_zscore = snapshot.get("orderbook_flow", {}).get("volume_zscore", 0)
    trade_rate = snapshot.get("orderbook_flow", {}).get("trade_rate", 0)
    funding_rate = snapshot.get("derivatives", {}).get("funding_rate_pct", 0) / 100
    open_interest = snapshot.get("derivatives", {}).get("open_interest", 0)
    oi_change = snapshot.get("derivatives", {}).get("open_interest_change_pct", 0)
    oi_zscore = snapshot.get("derivatives", {}).get("open_interest_zscore", 0)
    oi_classification = snapshot.get("derivatives", {}).get("price_oi_classification", "")
    liquidations = snapshot.get("derivatives", {}).get("liquidations_1m", 0)
    regime = snapshot.get("regime_signal", {}).get("regime", "neutral")
    signal_score = snapshot.get("regime_signal", {}).get("signal_score", 0)
    signal_conf = snapshot.get("regime_signal", {}).get("signal_confidence", 0)
    signal_summary = snapshot.get("regime_signal", {}).get("signal_summary", "")
    risk_level = snapshot.get("regime_signal", {}).get("risk_level", "medium")
    data_fresh = snapshot.get("regime_signal", {}).get("data_fresh", True)
    chart = snapshot.get("chart", {})
    ema20 = chart.get("ema20")
    ema50 = chart.get("ema50")
    ema200 = chart.get("ema200")
    rsi = chart.get("rsi14")
    macd = chart.get("macd_histogram")
    support = chart.get("support")
    resistance = chart.get("resistance")
    signal_status = chart.get("signal_status")
    signal_strength = chart.get("signal_strength")
    walls = snapshot.get("orderbook_flow", {}).get("walls", [])
    liquidity_gaps = snapshot.get("orderbook_flow", {}).get("liquidity_gaps", [])
    large_trade = snapshot.get("orderbook_flow", {}).get("large_trade", {})
    basis = snapshot.get("basis", {})
    basis_pct = basis.get("basis_pct")
    basis_state = basis.get("basis_state")
    mark_basis = basis.get("mark_basis_pct")
    robust_z = basis.get("robust_zscore")
    movement = basis.get("movement")
    universe = snapshot.get("universe", {})
    btc_dom = universe.get("btc_dominance_pct")
    usdt_dom = universe.get("usdt_dominance_pct")
    mcap_change = universe.get("market_cap_change_24h_pct")
    regime_label = universe.get("regime_label")
    regime_summary = universe.get("regime_summary")
    scalping = universe.get("scalping_filter")
    active = universe.get("active_symbols", {})

    # Build walls for liquidity engine
    wall_objects = []
    for w in walls:
        wall_objects.append(
            SimpleNamespace(
                status="appeared",
                side=w.get("side"),
                price=w.get("price"),
                notional_usdt=w.get("notional_usdt"),
                distance_pct=w.get("distance_pct"),
                robust_zscore=w.get("robust_zscore"),
            )
        )

    vacuum_objects = []
    for v in liquidity_gaps:
        vacuum_objects.append(
            SimpleNamespace(
                direction=v.get("direction"),
                width_pct=v.get("width_pct"),
                vacuum_score=v.get("vacuum_score"),
            )
        )

    news = snapshot.get("news", [])
    news_items = []
    for n in news:
        news_items.append(
            SimpleNamespace(
                title=n.get("title"),
                sentiment=n.get("sentiment"),
                event_type=n.get("event_type"),
                importance=n.get("importance"),
                published_at=n.get("published_at"),
                mentioned_assets=[symbol.replace("USDT", "")],
            )
        )

    now = datetime.now(UTC)

    return SimpleNamespace(
        settings=SimpleNamespace(stale_after_seconds=90),
        latest={
            (market, symbol): {
                "price": price,
                "price_change_pct": price_change,
                "quote_volume": quote_volume,
                "delta": delta,
                "cvd": cvd,
                "spread_bps": spread_bps,
                "imbalance": imbalance,
                "volume_zscore": volume_zscore,
                "trade_rate": trade_rate,
                "funding_rate": funding_rate,
                "open_interest": open_interest,
                "open_interest_change_pct": oi_change,
                "open_interest_zscore": oi_zscore,
                "price_oi_classification": oi_classification,
                "liquidations_1m": liquidations,
                "regime": regime,
                "intelligence": {
                    "score": signal_score * 100 if signal_score else 0,
                    "confidence": signal_conf * 100 if signal_conf else 0,
                    "summary": signal_summary,
                    "risk_level": risk_level,
                    "data_fresh": data_fresh,
                },
                "last_update": now,
                "last_large_trade": large_trade if large_trade else None,
            }
        },
        derivatives=SimpleNamespace(states={symbol: {}}),
        spot_futures=SimpleNamespace(
            states={
                symbol: {
                    "basis": {
                        "readiness": "ready",
                        "basis_pct": basis_pct,
                        "basis_state": basis_state,
                        "mark_basis_pct": mark_basis,
                        "robust_zscore": robust_z,
                        "movement": movement,
                    }
                }
            }
        ),
        liquidity=SimpleNamespace(
            last_results={
                (market, symbol): {
                    "walls": wall_objects,
                    "vacuum": vacuum_objects,
                }
            }
        ),
        dominance_monitor=SimpleNamespace(
            diagnostics=lambda: {
                "values": {
                    "BTC.D": btc_dom,
                    "USDT.D": usdt_dom,
                    "market_cap_change_24h_pct": mcap_change,
                },
                "regime": {"label": regime_label, "summary": regime_summary, "scalping_filter": scalping},
                "last_sample_at": now.isoformat(),
            }
        ),
        universe=SimpleNamespace(active=lambda m: active.get(m, [])),
        news_intelligence=SimpleNamespace(
            to_ai_summary=lambda max_items=15: {
                "count": len(news_items),
                "items": [
                    {
                        "title": n.title,
                        "sentiment": n.sentiment,
                        "event_type": n.event_type,
                        "importance": n.importance,
                        "published_at": n.published_at,
                        "mentioned_assets": n.mentioned_assets,
                    }
                    for n in news_items
                ],
            }
        ),
    )


class ConfidenceCollector:
    """Collects and analyzes confidence scores from analytical framework runs."""

    def __init__(self):
        self.confidences: list[float] = []
        self.quality_scores: list[float] = []
        self.publish_decisions: list[bool] = []
        self.durations: list[float] = []
        self.symbols: list[str] = []
        self.reports: list[AnalyticalReport] = []

    def add_result(self, report: AnalyticalReport):
        self.confidences.append(report.overall_confidence)
        self.quality_scores.append(report.quality_score)
        self.publish_decisions.append(report.publish_decision)
        self.durations.append(report.total_duration_ms)
        self.symbols.append(report.symbol)
        self.reports.append(report)

    def compute_statistics(self) -> dict[str, Any]:
        """Compute statistics on collected confidence scores."""
        if not self.confidences:
            return {}

        confidences = self.confidences
        below_60 = sum(1 for c in confidences if c < 0.6)
        below_65 = sum(1 for c in confidences if c < 0.65)

        return {
            "count": len(confidences),
            "mean": statistics.mean(confidences),
            "median": statistics.median(confidences),
            "stdev": statistics.stdev(confidences) if len(confidences) > 1 else 0.0,
            "min": min(confidences),
            "max": max(confidences),
            "percent_below_0_60": (below_60 / len(confidences)) * 100,
            "percent_below_0_65": (below_65 / len(confidences)) * 100,
            "quality_mean": statistics.mean(self.quality_scores) if self.quality_scores else 0,
            "publish_rate": (sum(self.publish_decisions) / len(self.publish_decisions)) * 100 if self.publish_decisions else 0,
            "avg_duration_ms": statistics.mean(self.durations) if self.durations else 0,
        }

    def build_histogram(self, bins: int = 10) -> dict[str, Any]:
        """Build histogram of confidence scores."""
        if not self.confidences:
            return {"bins": [], "counts": []}

        min_val = min(self.confidences)
        max_val = max(self.confidences)
        bin_width = (max_val - min_val) / bins if max_val > min_val else 0.1

        bin_edges = [min_val + i * bin_width for i in range(bins + 1)]
        counts = [0] * bins

        for c in self.confidences:
            for i in range(bins):
                if i == bins - 1:
                    if bin_edges[i] <= c <= bin_edges[i + 1]:
                        counts[i] += 1
                        break
                elif bin_edges[i] <= c < bin_edges[i + 1]:
                    counts[i] += 1
                    break

        return {
            "bin_edges": bin_edges,
            "counts": counts,
            "bin_labels": [f"{bin_edges[i]:.2f}-{bin_edges[i+1]:.2f}" for i in range(bins)],
        }

    def to_json(self) -> dict[str, Any]:
        """Export all data as JSON."""
        return {
            "statistics": self.compute_statistics(),
            "histogram": self.build_histogram(),
            "raw_data": {
                "confidences": self.confidences,
                "quality_scores": self.quality_scores,
                "publish_decisions": self.publish_decisions,
                "durations_ms": self.durations,
                "symbols": self.symbols,
            },
            "timestamp": datetime.now(UTC).isoformat(),
        }


@pytest.mark.asyncio
async def test_confidence_distribution_100_cycles():
    """AI-01: Run 100+ cycles and collect confidence distribution."""
    collector = ConfidenceCollector()
    mock_client = MockAIClient()

    # We have 7 symbols, need ~15 cycles per symbol = 105 total
    cycles_per_symbol = 15
    total_cycles = len(SYMBOLS) * cycles_per_symbol

    log.info(f"Starting AI-01 confidence distribution test: {total_cycles} cycles across {len(SYMBOLS)} symbols")

    for symbol in SYMBOLS:
        snapshot = _load_market_snapshot(symbol)
        runtime = _build_test_runtime(snapshot)

        for cycle in range(cycles_per_symbol):
            framework = AnalyticalFramework(runtime, persona=DEFAULT_PERSONA, ai_client=mock_client)
            report = await framework.analyze(symbol, market_type="spot", interval="4h")

            collector.add_result(report)

            if (cycle + 1) % 5 == 0:
                log.info(f"  {symbol}: completed {cycle + 1}/{cycles_per_symbol} cycles, confidence={report.overall_confidence:.3f}")

    # Verify we hit 100+ cycles
    assert collector.confidences, "No confidence scores collected"
    assert len(collector.confidences) >= 100, f"Expected 100+ cycles, got {len(collector.confidences)}"

    # Compute and log statistics
    stats = collector.compute_statistics()
    histogram = collector.build_histogram()

    log.info("=" * 60)
    log.info("AI-01 CONFIDENCE DISTRIBUTION RESULTS")
    log.info("=" * 60)
    log.info(f"Total cycles: {stats['count']}")
    log.info(f"Mean confidence: {stats['mean']:.4f}")
    log.info(f"Median confidence: {stats['median']:.4f}")
    log.info(f"Std deviation: {stats['stdev']:.4f}")
    log.info(f"Min confidence: {stats['min']:.4f}")
    log.info(f"Max confidence: {stats['max']:.4f}")
    log.info(f"% below 0.60 threshold: {stats['percent_below_0_60']:.2f}%")
    log.info(f"% below 0.65 threshold: {stats['percent_below_0_65']:.2f}%")
    log.info(f"Mean quality score: {stats['quality_mean']:.2f}")
    log.info(f"Publish rate: {stats['publish_rate']:.2f}%")
    log.info(f"Avg duration: {stats['avg_duration_ms']:.2f}ms")
    log.info("")
    log.info("Histogram:")
    for label, count in zip(histogram["bin_labels"], histogram["counts"]):
        bar = "█" * (count * 2)
        log.info(f"  {label}: {count:3d} {bar}")
    log.info("=" * 60)

    # Save results to file for AI-01 measurement
    output_dir = Path(__file__).parent / "output"
    output_dir.mkdir(exist_ok=True)

    results = collector.to_json()
    output_file = output_dir / f"confidence_distribution_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    log.info(f"Results saved to: {output_file}")

    # Also save CSV for easy analysis
    csv_file = output_dir / f"confidence_distribution_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.csv"
    with open(csv_file, "w", encoding="utf-8") as f:
        f.write("cycle,symbol,confidence,quality_score,publish_decision,duration_ms\n")
        f.writelines(f"{i},{sym},{conf:.4f},{qual:.2f},{pub},{dur:.2f}\n" for i, (sym, conf, qual, pub, dur) in enumerate(zip(
            collector.symbols,
            collector.confidences,
            collector.quality_scores,
            collector.publish_decisions,
            collector.durations,
        )))

    log.info(f"CSV saved to: {csv_file}")

    # Assertions for test verification
    assert stats["mean"] > 0, "Mean confidence should be positive"
    assert stats["stdev"] >= 0, "Std dev should be non-negative"
    assert 0 <= stats["percent_below_0_60"] <= 100, "Percentage should be 0-100"

    return results


@pytest.mark.asyncio
async def test_single_symbol_confidence():
    """Quick test for single symbol confidence distribution."""
    collector = ConfidenceCollector()
    mock_client = MockAIClient()

    symbol = "BTCUSDT"
    snapshot = _load_market_snapshot(symbol)
    runtime = _build_test_runtime(snapshot)

    # Run 20 cycles on one symbol
    for cycle in range(20):
        framework = AnalyticalFramework(runtime, persona=DEFAULT_PERSONA, ai_client=mock_client)
        report = await framework.analyze(symbol, market_type="spot", interval="4h")
        collector.add_result(report)

    stats = collector.compute_statistics()
    assert stats["count"] == 20
    assert stats["mean"] > 0

    log.info(f"Single symbol test: mean={stats['mean']:.4f}, std={stats['stdev']:.4f}")


if __name__ == "__main__":
    # Allow running directly
    asyncio.run(test_confidence_distribution_100_cycles())