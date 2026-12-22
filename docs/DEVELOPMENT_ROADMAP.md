# Development roadmap

This roadmap is based on the source audit dated 2026-12-04. Existing collection and intelligence modules should be extended in place; do not create a parallel application or replace the current database.

## A. Baseline and runtime safety

- Refresh the audit against source and the active health endpoint before each major stage.
- Keep public Binance collection read-only and keep Square credentials separate.
- Add schema changes through backward-compatible migrations or the repository's established initialization path; preserve historical rows.
- Record test commands and results with the exact date. Never infer live connectivity from unit tests.

## B. Chart Intelligence

- Add a bounded public kline client for Spot and USD-M Futures, with supported intervals `15m`, `1h`, `4h`, and `1d`, strict symbol/market validation, rate limits, timeouts, and source timestamps.
- Validate candle ordering, duplicates, OHLC consistency, volume, closure state, and age before analysis.
- Calculate indicators with documented warm-up requirements and deterministic formulas: EMA 20/50/200, RSI, MACD, VWAP, ATR, support/resistance, and explicit structure/breakout/sweep heuristics.
- Return evidence records with exact candle range, calculation parameters, generated time, and expiry. Return `no_signal` when evidence is insufficient or stale.
- Render a branded Arabic/RTL chart and export an image locally. Data-derived chart marks must be distinguishable from illustrative overlays.
- Add the dashboard Chart Studio only after the API and provenance contract are stable.

## C. Content Studio and evidence workflow

- Preserve the current content-event → evidence → draft → quality/review → approval → publisher chain.
- Define typed content templates for each requested format and event category. Every market claim must resolve to event evidence; no invented price or indicator values.
- Persist source facts, selected evidence, chart/image references, text version/hash, quality breakdown, reviewer decision, and publication result together.
- Add explicit editorial calendar state and local scheduling only after approval and publisher idempotency are durable.

## D. News Intelligence

- Select documented, permitted sources and store publisher, URL, published time, event time (when known), fetch time, language, and content hash.
- Deduplicate near-identical stories and separate reported facts from model interpretation.
- Associate affected symbols only when supported; measure observed price/volume/volatility windows without claiming causality.
- Keep news-only interpretations out of directional signals unless market evidence corroborates them.

## E. Image Studio

- Begin with local templates for covers and explanatory infographics; label illustrations as illustrative and charts as data-derived.
- Keep renderer interfaces provider-neutral. Do not require paid APIs or assume an API key.
- Store render inputs, source event, dimensions, output path/hash, and generation method for review.

## F. Binance Square publishing

- Reconcile implementation with the official `square-post` skill before adding formats. Its current source documents text posts, image posts (up to four images), articles with one cover, and video posts; the skill owns upload/polling/publishing through its scripts.
- Implement only officially supported script flows, with credential handling through environment variables or the official credential file convention, no key logging, final content preview, approval, and idempotency.
- Preserve ambiguous/timeout outcomes as unknown until reconciled. Never blindly retry a request that may have succeeded.
- Keep publishing human-approved by default. Automatic publishing requires a deliberate operational setting and complete validation gates.

## G. Dashboard and outcome journal

- Extend the current Streamlit dashboard with modules connected to real APIs and database records, not placeholder buttons.
- Persist each analysis snapshot unchanged, including data timestamp, symbol, market, interval, direction/scenario, levels, rationale, confidence, and expiry.
- Evaluate outcomes using a declared horizon and collision policy (for example, stop and target touched within the same candle). Never rewrite old forecasts or remove losses.
- Report coverage, missing outcomes, directional accuracy, target/stop rates, and sample sizes separately.

## H. Verification and rollout

- Unit-test calculation boundaries, data validation, freshness, duplicate handling, and idempotency.
- Integration-test API/database contracts using isolated temporary databases; do not point tests at active production files.
- Run a read-only live smoke check after deployment. Record network and credentials limitations accurately.
- Do not claim completion for a module until its API, persistence, dashboard path, documentation, and tests are all connected.

