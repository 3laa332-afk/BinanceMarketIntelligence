# Content writer architecture

`ContentWriterService` is a lifecycle task separate from market-data handlers. `ContextBuilder` admits fresh evidence only; `FactRegistry` assigns provenance; `StyleSelector` applies event/severity/conflict rules; the provider creates text; guards and `ConsistencyChecker` validate it; `QualityScorer` produces an eight-component score; and the repository commits the complete audit record atomically.

`WriterProvider.generate(context, style, constraints)` is the replaceable boundary. The deterministic provider is always available and default. The optional provider configuration never activates without explicit configuration and a key; no key is persisted or logged.

Editorial drafts present a selected evidence block once, then explain the event-specific condition that would support or weaken the reading. They should not repeat the same figures in a second monitoring paragraph or use a generic price-and-flow scenario for unrelated event types.

Rendered evidence keeps units attached to values: prices and notional flow use `USDT`, signed delta/CVD retain their sign, wall strength uses robust `Z` scores, and dimensionless order-book ratios are labeled as such. Liquidity-sensitive drafts also include a freshness-qualified `BTC.D`/`USDT.D` regime line and a general risk framework; when the dominance sample is stale or unavailable, the draft says so instead of implying a current reading.

When an event carries a live top-20 trend rank, the draft may identify the coin as currently trending, while explicitly treating popularity as context rather than evidence of price direction. No trend claim is added outside that live rank window.

The scheduled Binance Square path is signal-led rather than time-led: it considers dominance-level crossings, volume expansions with positive `z-score >= 3` and observed USDT volume, current order-book walls corroborated by depth and volume, and an evidence-backed live-ranking fallback ranked in the top five. The normal freshness, fact, compliance, similarity, approval, and publisher gates still apply. The publisher ranks eligible drafts by measured event quality and evidence, then applies global and per-symbol cooldowns and a daily cap.

The optional trade-scenario stage reads persisted Binance one-minute candles for the event's exact market. It requires a fresh sequence of 21 consecutive closed candles and a direction-aligned breakout, then derives a trigger, invalidation, and 1.5R/2.5R targets from the prior 20-candle range and 14-period ATR. It is not generated for dominance, liquidity, order-book wall, liquidation, large-trade, CVD, or volume-expansion events; those drafts retain confirmation and invalidation conditions without a directional setup. Other scenario blocks are appended with a five-minute expiry and matching `$coin` tag; validation and the existing approval gate are required before they can enter the publish queue. Missing or invalid candle evidence yields no scenario, and the system never places orders.


## Research reports and news-assisted drafts

`AIResearchWriter` composes durable reports from the existing closed-candle chart engine, News Intelligence items, generated chart covers, and earlier research records. It produces a thesis, evidence, cross-timeframe structure, related source links, conditional scenarios, risks, and conclusion. The current implementation is deterministic evidence synthesis (`ai_text_generation=false`); it does not claim to call a language model. Reports are stored in the existing SQLite database and deduplicated by source-report/news fingerprint.

High-importance, source-attributed, asset-mapped news with a classification score of at least 0.85 and publication age under two hours may produce at most one review draft per five-minute refresh cycle. Draft metadata retains the original URL and publication time and states that temporal overlap does not demonstrate causality. The draft enters the existing manual review path. Publisher auto-approval is not enabled by this workflow.

`GET /api/content-intelligence` reports only recorded published posts and manually entered audience counts. Topic recommendations require at least three posts with measured views and compare a topic with other values in the same content dimension. Exact persisted hashes and normalized-text similarity identify repeated content; no missing metrics are imputed.
