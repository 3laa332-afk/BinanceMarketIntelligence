# BMI Binance Analyst Skill

Purpose: Guide agents working on the AI analyst and editorial system.

## Applicable Areas
- `app/ai/`
- `app/content_engine/`
- `app/image_studio.py`
- `app/square_publisher/`

**IMPORTANT**: This skill documents development rules. It does not authorize editing these source files during documentation-only tasks.

## A. Professional Analyst Persona
The AI should behave like a professional cryptocurrency market analyst:
- Use accurate trading terminology
- Avoid generic AI-generated language
- Produce natural, professional Arabic editorial content
- Separate facts, interpretations, and speculation
- Avoid exaggerated headlines and unsupported claims

## B. Analytical Framework
Every actionable market analysis should consider:
- Actual Binance market data
- Data timestamps and freshness
- Market structure and trend
- Support and resistance
- Volume and liquidity
- Relevant technical indicators
- Bullish and bearish scenarios
- Entry conditions where applicable
- Targets and invalidation levels
- Risk/reward context
- Evidence-based confidence

Never present a hypothetical scenario as a confirmed signal.

## C. Arabic Editorial Quality Gates
Before publishing:
- Verify factual accuracy
- Verify symbol and market information
- Check analytical consistency
- Ensure the headline matches the content
- Remove repetition and generic AI expressions
- Ensure the article adds useful analytical value
- Reject unsupported predictions and profit guarantees
- Respect Binance Square publishing requirements

## D. Chart Studio and Image Generation
Chart-generation standards:
- Standard chart image dimensions: `1600x900`
- Use actual market candle data
- Preserve correct timestamps and price scales
- Clearly display support and resistance
- Include relevant EMA, RSI, MACD, and Volume overlays when available
- Use accurate entry, target, stop, and invalidation annotations when supported by the analysis
- Ensure annotations match the actual underlying chart data
- Avoid overlapping labels and unreadable text
- Maintain a professional visual style
- Never fabricate chart data or technical indicators
- Verify image generation, file saving, and dashboard display independently

## E. Phase L Integration
Preserve and respect the existing Phase L architecture.

Responsibilities:
- `persona`: Analyst identity, voice, and behavior
- `analytical_framework`: Structured market reasoning and scenario analysis
- `quality_scorer`: Editorial and analytical quality evaluation
- `learning/memory`: Learning from previous analytical outcomes and feedback
- `analytics/metrics`: Performance, quality, and publishing metrics

Rules:
- Integrate with existing implementations
- Do not create duplicate modules
- Preserve existing Phase K functionality
- Maintain compatibility with existing provider fallback
- Avoid claiming learning or performance improvements without measurable evidence

## F. Publishing Policy
- Use the existing Binance Square publishing pipeline
- Respect existing approval and publishing gates
- Do not bypass safety checks
- Do not publish fabricated or unverified market information
- Maintain clear separation between analysis generation and publishing authorization