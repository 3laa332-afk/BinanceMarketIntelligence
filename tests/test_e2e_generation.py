#!/usr/bin/env python3
"""
End-to-end test for article generation, market analysis, and trade recommendations.
"""
import asyncio
import json
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


async def test_research_writer():
    """Test AIResearchWriter.generate() for article generation."""
    print("\n" + "=" * 60)
    print("TEST: AIResearchWriter Article Generation")
    print("=" * 60)

    from app.config import get_settings
    from app.runtime import MarketRuntime
    from app.research_writer import AIResearchWriter

    settings = get_settings()
    runtime = MarketRuntime(settings)

    # Initialize databases
    await runtime.database.initialize()
    await runtime.telemetry_database.initialize()

    writer = runtime.research_writer

    # Test generate with a known symbol
    symbol = "BTCUSDT"
    market_type = "futures"

    print(f"\nGenerating article for {symbol} ({market_type})...")
    try:
        # Research types: daily_technical, full_market, altcoin_analysis, bitcoin_ethereum,
        # liquidity_analysis, news_analysis, comparison, weekly_report, scenarios, educational
        article = await writer.generate("daily_technical", symbol=symbol, market_type=market_type)

        print("[OK] Article generated successfully")
        print(f"  Article ID: {article.get('article_id', 'N/A')[:16]}...")
        print(f"  Research Type: {article.get('research_type')}")
        print(f"  Title: {article.get('title', 'N/A')[:80]}")
        print(f"  Symbol: {article.get('reports', [{}])[0].get('symbol', 'N/A')}")
        print(f"  Market Type: {article.get('reports', [{}])[0].get('market_type', 'N/A')}")
        print(f"  Sections: {len(article.get('sections', []))}")
        print(f"  Has AI Scenario: {'scenario' in article and article['scenario'] is not None}")
        if article.get('scenario'):
            print(f"  Scenario Keys: {list(article['scenario'].keys())}")

        # Verify structure
        required_keys = ['article_id', 'research_type', 'title', 'sections', 'generated_at']
        for key in required_keys:
            assert key in article, f"Missing required key: {key}"

        print("\n[OK] Article structure validation passed")
        return True

    except Exception as e:
        print(f"[FAIL] Article generation failed: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        await runtime.database.close()
        await runtime.telemetry_database.close()


async def test_content_engine():
    """Test ContentEngine for market analysis and trade recommendations."""
    print("\n" + "=" * 60)
    print("TEST: Content Engine - Market Analysis & Trade Recommendations")
    print("=" * 60)

    from app.config import get_settings
    from app.runtime import MarketRuntime
    from app.content_engine.writer.engine import (
        StyleSelector,
        FactRegistry,
        ContextBuilder,
        DeterministicTemplateProvider,
        ComplianceGuard,
        HumorGuard,
        ConsistencyChecker,
        QualityScorer,
        WritingContext,
        WritingStyle,
        DraftFact,
    )
    from app.content_engine.models import MarketContentEvent, EventType, EvidenceItem

    settings = get_settings()
    runtime = MarketRuntime(settings)

    await runtime.database.initialize()
    await runtime.telemetry_database.initialize()

    try:
        # Test the content engine components
        print("\n[1] Testing StyleSelector...")
        style_selector = StyleSelector()
        from datetime import datetime, UTC
        from uuid import uuid4

        now = datetime.now(UTC)
        evidence_id = str(uuid4())
        event_id = str(uuid4())

        mock_evidence = EvidenceItem(
            evidence_id=evidence_id,
            event_id=event_id,
            evidence_type="volume_zscore",
            source_module="market_scanner",
            source_group="volume",
            source_market="futures",
            symbol="BTCUSDT",
            observed_at=now,
            source_event_time=now,
            value=3.5,
            unit="degree_z",
            relation="supports",
            freshness_status="fresh",
            freshness_seconds=10,
            explanation_ar="انحراف معياري مرتفع في الحجم",
            calculation_version="1.0",
        )

        mock_event = MarketContentEvent(
            event_id=event_id,
            symbol="BTCUSDT",
            market="futures",
            event_type=EventType.VOLUME_EXPANSION,
            detected_at=now,
            event_time=now,
            window_start=now,
            window_end=now,
            direction="bullish",
            title_hint="ارتفاع كبير في الحجم",
            summary_hint="تم رصد حجم تداول غير عادي على BTCUSDT",
            event_score=85.0,
            confidence_score=80.0,
            data_completeness=90.0,
            freshness_status="fresh",
            readiness_status="ready",
            severity="medium",
            calculation_version="1.0",
            evidence=[mock_evidence],
            conflicting_evidence_count=0,
        )
        style = style_selector.select(mock_event)
        print(f"    Selected style: {style}")

        print("\n[2] Testing FactRegistry...")
        fact_registry = FactRegistry()
        draft_id = str(uuid4())
        facts = fact_registry.build(mock_event, draft_id)
        print(f"    Extracted {len(facts)} facts")

        print("\n[3] Testing ContextBuilder...")
        context_builder = ContextBuilder()
        context = context_builder.build(mock_event, draft_id)
        print(f"    Built context for symbol: {context.symbol}")

        print("\n[4] Testing DeterministicTemplateProvider...")
        template_provider = DeterministicTemplateProvider()
        result = template_provider.generate(context, context.suggested_style, {})
        print(f"    Template generated: {result.get('headline', 'N/A')[:50]}")

        print("\n[5] Testing ComplianceGuard...")
        guard = ComplianceGuard()
        violations = guard.check("BTCUSDT is a great buy opportunity!")
        print(f"    Compliance violations: {len(violations)}")

        print("\n[6] Testing HumorGuard...")
        humor_guard = HumorGuard()
        humor_violations = humor_guard.check("BTCUSDT to the moon!", 1, mock_event)
        print(f"    Humor violations: {len(humor_violations)}")

        print("\n[7] Testing ConsistencyChecker...")
        consistency = ConsistencyChecker()
        consistency_violations = consistency.check("BTCUSDT price is 50000", facts, mock_event)
        print(f"    Consistency violations: {len(consistency_violations)}")

        print("\n[8] Testing QualityScorer...")
        scorer = QualityScorer()
        test_text = "BTCUSDT is showing strong bullish momentum with increasing volume. The price action confirms the trend."
        quality = scorer.score(test_text, context, violations + humor_violations + consistency_violations)
        print(f"    Quality score: {quality.quality_score:.1f}")

        # Test full content generation pipeline
        print("\n[9] Testing ContentWriterService config and service...")
        from app.content_engine.writer.config import ContentWriterConfig
        config = ContentWriterConfig(
            enabled=True,
            provider="deterministic",
            default_length="medium",
            scan_interval_seconds=60,
            maximum_event_age_seconds=3600,
            maximum_drafts_per_scan=1,
        )
        print(f"    Config loaded: {config.enabled}")

        from app.content_engine.writer.service import ContentWriterService
        service = ContentWriterService(runtime, config)
        print(f"    Service initialized successfully")

        print("\n[OK] Content Engine component tests passed")
        return True

    except Exception as e:
        print(f"[FAIL] Content Engine test failed: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        await runtime.database.close()
        await runtime.telemetry_database.close()


async def test_market_intelligence():
    """Test market intelligence engines for trade recommendations."""
    print("\n" + "=" * 60)
    print("TEST: Market Intelligence Engines - Trade Recommendations")
    print("=" * 60)

    from app.config import get_settings
    from app.runtime import MarketRuntime
    from app.engines.market_intelligence_engine import compose_signal
    from app.engines.regime_engine import detect_regime
    from app.engines.evidence_fusion_engine import EvidenceFusionEngine

    settings = get_settings()
    runtime = MarketRuntime(settings)

    await runtime.database.initialize()
    await runtime.telemetry_database.initialize()

    try:
        # Test regime detection
        print("\n[1] Testing Regime Detection...")
        regime = detect_regime(price_change_pct=0.5, volume_zscore=1.5, spread_bps=5)
        print(f"    Regime: {regime}")

        # Test signal composition
        print("\n[2] Testing Signal Composition...")
        signal = compose_signal(
            symbol="BTCUSDT",
            market_type="futures",
            flow_delta=100000,
            volume_zscore=2.0,
            imbalance=0.3,
            regime=regime,
            fresh=True,
        )
        print(f"    Signal Score: {signal.score}")
        print(f"    Confidence: {signal.confidence}")
        print(f"    Summary: {signal.summary}")

        # Test evidence fusion
        print("\n[3] Testing Evidence Fusion Engine...")
        fusion = EvidenceFusionEngine(runtime)
        # This requires market data to work properly
        print(f"    Engine initialized: {fusion is not None}")

        print("\n[OK] Market Intelligence Engine tests passed")
        return True

    except Exception as e:
        print(f"[FAIL] Market Intelligence test failed: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        await runtime.database.close()
        await runtime.telemetry_database.close()


async def main():
    print("=" * 60)
    print("END-TO-END GENERATION TESTS")
    print("=" * 60)

    results = {}

    # Run tests
    results['research_writer'] = await test_research_writer()
    results['content_engine'] = await test_content_engine()
    results['market_intelligence'] = await test_market_intelligence()

    # Summary
    print("\n" + "=" * 60)
    print("END-TO-END TEST SUMMARY")
    print("=" * 60)
    for test_name, passed in results.items():
        status = "[PASS]" if passed else "[FAIL]"
        print(f"  {test_name}: {status}")

    all_passed = all(results.values())
    print(f"\nOverall: {'ALL TESTS PASSED' if all_passed else 'SOME TESTS FAILED'}")
    print("=" * 60)

    return all_passed


if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)