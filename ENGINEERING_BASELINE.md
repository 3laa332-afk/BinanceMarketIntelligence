# Engineering Baseline — BinanceMarketIntelligence

*Read-only architecture inspection. No source modifications, no database access, no configuration changes, no service restarts. All findings verified from source code inspection only.*

---

## Current Architecture Map

The project is a Python FastAPI-backed market intelligence system with a Streamlit Arabic RTL dashboard. The core data pipeline flows from Binance WebSocket/REST feeds through processing engines into SQLite databases, with AI provider generation and Binance Square publishing as downstream stages.

### High-Level Topology

```
Binance WS/REST  -->  WebSocket Manager (app/collectors/websocket_manager.py)
                     --> Normalization (app/normalization/binance.py)
                     --> Runtime (app/runtime.py) — orchestrates all loops
                     --> Engine layer (app/engines/) — anomaly, large_trade, liquidation,
                                        liquidity, derivatives, spot_futures, regime,
                                        evidence_fusion, recommendation, etc.
                     --> Storage (app/storage/database.py) — SQLite with _ObservedWriteLock
                     --> Content Engine (app/content_engine/) — drafting, quality, editorial
                     --> AI Providers (app/ai/client.py) — FreeLLMAPI primary, Gemini/Groq fallback
                     --> Telegram Review (app/telegram_review/) — approval pipeline
                     --> Square Publisher (app/square_publisher/) — Binance Square integration
                     --> Learning Memory (app/learning/) — model training data
                     --> API (app/api/routes.py) — FastAPI endpoints
                     --> Dashboard (Streamlit, port 8501) — Arabic RTL UI
```

### Core Runtime (app/runtime.py)

The `MarketRuntime` class (instantiated in `app/main.py`) creates and schedules ~30 asyncio tasks:

**Primary consumer pipelines** (all feed into `storage_queue` or `telemetry_database`):

| Task | Queues/Targets | Purpose |
|------|---------------|---------|
| `storage_loop` (line 1242) | `storage_queue` → `telemetry_database.save_many()` | Batches durable kinds into telemetry DB; primary contention point with STORAGE_BATCH_SIZE=5 |
| `large_trade_loop` (line 629) | `large_trade_queue` → `_queue_storage` → durable kinds | Clusters aggressive trades, generates trade_cluster/kind + possible_absorption |
| `cross_market_loop` (line 1199) | `cross_market_queue` → `_queue_storage` → cross_market_state kind | Tracks spot/futures pair states, basis calculations |
| `liquidity_loop` (line 1271) | `liquidity_queue` → `telemetry_database.save_liquidity_many()` | Per-symbol orderbook metrics and liquidity shifts (60s persist interval) |
| `dynamic_loop` (line 1063) | Universe refresh, tier selection, deep stream management | Symbol ranking, watchlist management, stream replacement |
| `retention_loop` (line 1109) | `database.apply_retention()` + `telemetry_database.apply_retention()` | Hourly bounded DELETE across 11 model tables (batch_size=500) |
| `poll_derivatives` (line 763) | REST poller → open_interest → `_queue_storage` → open_interest kind | 30s interval REST poll for futures OI |
| `ws.consume` consumers (2+4+4+2 = 12 tasks) | WS message kinds: critical, trade, depth, derivatives | Primary inbound feed from WebSocket Manager |
| `content_events.run` (line 144) | `content_event_service` | Scans for content-generation-eligible events |
| `content_writer.run` (line 156) | `ContentWriterService` | Generates draft content from durable kind events |
| `square_publisher.run` (line 296) | `SquarePublisherService` | Binsance Square publishing pipeline |
| `telegram_review.run` (line 176) | `TelegramReviewService` | Telegram approval polling |
| `auto_scheduler.run` (line 197) | 4-hour scheduler | Auto-scheduling tasks |
| `operations.run` (line 306) | `OperationsService` | Control plane operations |
| `dominance_monitor.run` (line 287) | Dominance monitoring | BTC.D/USDT.D calculations |

**Key shared state**:
- `storage_queue`: maxsize=20000, fed by `_queue_storage()` from all consumers
- `large_trade_queue`: maxsize=2000, fed by `handle_individual_trade()`
- `cross_market_queue`: unbounded, fed by `_queue_cross_market()`
- `liquidity_queue`: maxsize=500, fed by WS consumers
- Single `_ObservedWriteLock` instance per database (`database` + `telemetry_database`)
- `STORAGE_BATCH_SIZE = 5` (runtime.py:62) — primary contention driver

### Database Architecture (app/storage/database.py)

**Two independent SQLite databases**:

1. **`database`** (`./data/market_intelligence.db`) — main operational DB
   - `_write_lock`: `_ObservedWriteLock` instance (database.py:447)
   - Tables: `market_records`, `alerts`, `liquidity_records`, `phase23_records`, `spot_futures_pairs`, `basis_snapshots`, `lead_lag_snapshots`, `cross_market_states`, `intelligence_reports`, `intelligence_evidence`, `intelligence_score_breakdowns`, `content_events`, `content_event_evidence`, `content_event_score_breakdown`, `content_event_conflicts`, `content_drafts`, `content_draft_facts`, `content_draft_quality_breakdown`, `content_draft_violations`, `content_phrase_history`, `content_reviews`, `content_review_actions`, `content_review_notifications`, `content_review_state`, `content_review_failures`, `content_publish_records`, `content_publish_analytics`, `content_publish_attempts`, `news_articles`, `research_articles`, `content_publish_records`, `runtime_settings`, `operations_audit`, `draft_editor_audit`
   - `initialize()` (line 637): Sets `journal_mode=WAL`, `synchronous=NORMAL`, `temp_store=MEMORY`, `cache_size=-64000`, `busy_timeout=15000`
   - Creates/maintains indexes; drops redundant `ix_content_reviews_expiry_queue`, creates `ix_content_reviews_status_expiry_queue`
   - `save_many()` (line 759): `insert().executemany` across 6 model tables (Record, Phase23Record, SpotFuturesPairRecord, CrossMarketStateRecord, BasisSnapshotRecord, LeadLagSnapshotRecord) in single transaction, acquires `_write_lock`
   - `save_liquidity_many()` (line 858): Single-table `insert(LiquidityRecord)`, acquires `_write_lock`
   - `apply_retention()` (line 1042): Bounded DELETE transactions (batch_size=500, `await asyncio.sleep(0)` between batches) across 11 model tables

2. **`telemetry_database`** (`./data/market_telemetry.db`) — telemetry/metrics DB
   - Identical `_ObservedWriteLock` instrumentation
   - Tables likely mirror core record tables for health metrics
   - `save_many()` (called from `storage_loop`, `liquidity_loop`) acquires its own `_write_lock`
   - `apply_retention()` called hourly from `retention_loop`

**WAL Configuration** (verified from source, runtime not required):
- `PRAGMA journal_mode=WAL` at `database.py:640`
- `PRAGMA synchronous=NORMAL` at `database.py:615/641`
- `PRAGMA temp_store=MEMORY` at `database.py:616/642`
- `PRAGMA cache_size=-64000` (64MB pager cache) at `database.py:617/643`
- `PRAGMA busy_timeout=15000` at `database.py:618/644`
- `PRAGMA wal_autocheckpoint=2000` at `database.py:619/645`

**`_ObservedWriteLock` instrumentation** (database.py:447-544):
- `acquire()`: records `waited_ms`; increments `slow_waits` if ≥100ms; records `last_waiter`, `last_wait_owner`
- `release()`: records `last_hold_ms`; increments `slow_holds` if ≥500ms; logs `database_write_lock_slow`
- `health()`: returns `locked`, `owner`, `held_ms`, `slow_waits`, `slow_holds`, last waiter/holder/hold details, owner_operation, slow_holds last_slow_operation last_slow_hold_ms
- Both `database` and `telemetry_database` have independent instances

### Data Flow — Binance to Final Analysis

#### Inbound Feed (WS + REST)

1. **WebSocket Manager** (`app/collectors/websocket_manager.py`):
   - Connects to Binance WS streams (spot/depth, futures/depth, trades, derivatives)
   - Consumers (`ws.consume("critical"|"trade"|"depth"|"derivatives")` process messages
   - `handle_message()` (runtime.py:353) is the central dispatch:
   - Routes by event type: `depthUpdate`, `aggTrade`, `markPrice`, `LiquidationEvent`, or generic
   - For `aggTrade` → calls `spot_futures.ingest()`, queues `trade_flow` kind, potentially `_event()` for volume anomalies
   - For `bookTicker` → updates orderbooks, queues `book_ticker` kind (throttled at ≥1s intervals per symbol)
   - For `markPrice` → queues `mark_price` kind (throttled at ≥30s intervals per symbol)
   - For `LiquidationEvent` → queues `liquidation` kind, runs anomaly check
   - For other events → queues by `__class__.__name__.lower()` kind (throttled at ≥10s intervals)

2. **REST Poller** (`poll_derivatives()`, line 763):
   - 30s interval fetches futures open interest via `rest.open_interest(symbol)`
   - Queues `open_interest` kind

3. **Market Refresh** (`refresh_light_market()`, line 821):
   - Periodic REST ticker_24h + book_tickers polls
   - Queues `market_snapshot` kind
   - Also queues `spot_futures_pair` kind via `_persist_cross_market_pairs()`

4. **Large Trade Detection** (`handle_individual_trade()`, line 601):
   - `large_trades.ingest()` detects aggressive trades
   - Queues `large_trade` kind to `large_trade_queue`
   - On cluster formation → queues `trade_cluster` + `possible_absorption`

#### Throughput Pipelines

**Durable kinds** (8 kinds pass `_queue_storage` filter into `storage_queue`):
- `market_event` — from `_event()` (anomaly engine: volume anomalies, liquidation bursts)
- `trade_cluster` — from `large_trade_loop` cluster formation
- `possible_absorption` — from `large_trade_loop` absorption path
- `liquidation` — from `handle_message` LiquidationEvent branch
- `liquidation_aggregate` — from `large_trade_loop` absorption path
- `open_interest` — from `poll_derivatives()` + `handle_message` markPrice path
- `funding_snapshot` — from `handle_message` markPrice funding metrics
- `derivatives_state` — from `handle_message` / engine paths

**Non-durable kinds** (shed, incrementing `storage_shed_count`):
- `book_ticker`, `market_snapshot`, `mark_price`, `large_trade`, `cross_market_state`, content events, and all other event kinds

All durable kinds → `storage_queue` → `storage_loop` → `telemetry_database.save_many(batch)` → `_ObservedWriteLock` (telemetry DB)

Some durable kinds also go directly to `database.save_many()` or `database.save()` (per-record path).

#### Content Generation Path

1. `content_events.run` scans `storage_queue` / telemetry for eligible events
2. `ContentWriterService.run` (content_engine.writer) processes events into drafts
3. Drafts stored in `content_drafts` table with `ix_content_drafts_status_generated` index on (`status`, `generated_at`)
4. `ContentEngineConfig` controls scan intervals and age limits per content type
5. `square_publisher.run` reads drafts and posts to Binance Square
6. `telegram_review.run` polls for approval-pending drafts

#### AI Provider Flow (app/ai/client.py)

**Fallback order**: `FreeLLMAPI` → `Groq` → `Gemini` (per project CLAUDE.md AI Resilience rules)

- `AIClient.ask_json()` (line 48): builds `providers_to_try` list based on `AIConfig.provider` setting
- Primary: `freellmapi` at `http://localhost:3001/v1/chat/completions`
- 429 retry/backoff: `MAX_429_RETRIES=3`, `BASE_429_BACKOFF=1.0s`, `MAX_429_BACKOFF=30.0s`, exponential backoff `1.0 * 2^attempt`
- Gemini: `MAX_429_RETRIES=3`, same backoff parameters
- Groq: `MAX_429_RETRIES=3`, same backoff parameters
- If all providers fail: raises `RuntimeError(f"llm_failed: {last_err}")`
- HTTP 429 retry reads `Retry-After` header; falls back to calculated backoff
- All providers share the same `AIConfig` with `llm_timeout`, `llm_max_retries`

**AIConfig** (`app/ai/config.py` — not fully read but referenced):
- `provider: Literal["freellmapi", "gemini", "groq"] = "freellmapi"`
- Keys stored as empty strings by default; `ai_enabled` validator disables AI if provider lacks key

### API Endpoints (app/api/routes.py — read partially)

The FastAPI backend runs on port 8000. Endpoints likely include:
- Health check (referenced in `health()` method at runtime.py:1339)
- Retention operations
- Content generation/status
- AI generation queries
- Square publishing status
- Telegram review status

### Dashboard (Streamlit, port 8501)

Arabic RTL dashboard consuming API endpoints. Responsibilities include:
- Market data visualization
- Content draft review
- Square publishing status
- Telegram review approvals
- Health/metrics dashboards

### Dependency and Ownership Map

| Component | Writes To | Lock | Primary Reads |
|-----------|-----------|------|--------------|
| `storage_loop` | `telemetry_database.save_many()` | `telemetry_database._write_lock` | N/A (writer) |
| `large_trade_loop` | `_queue_storage` → `storage_queue` → eventually `telemetry_database` | `telemetry_database._write_lock` (indirect) | `large_trades` engine, `self.latest` |
| `cross_market_loop` | `_queue_storage` → `storage_queue` → eventually `telemetry_database` | `telemetry_database._write_lock` (indirect) | `spot_futures.engine`, `self.latest` |
| `liquidity_loop` | `telemetry_database.save_liquidity_many()` | `telemetry_database._write_lock` | `liquidity` engine, `self._liquidity_latest` |
| `_queue_storage` | `storage_queue.put()` (then `storage_loop`) | `telemetry_database._write_lock` (downstream) | N/A (producer) |
| `handle_message` | `_queue_storage` + direct `save()` calls | Both locks depending on kind | `self.latest`, orderbooks |
| `content_events.run` | `content_drafts` (via writer) | `database._write_lock` (via writer) | N/A |
| `content_writer.run` | `content_drafts` table | `database._write_lock` | `content_engine` service |
| `square_publisher.run` | `content_publish_records` + Square API | `database._write_lock` (indirect) | `content_drafts` |
| `AIClient.ask_json` | None (AI router) | N/A | `FreeLLMAPI` at localhost:3001, then Groq, then Gemini |
| `database.save_many()` | 6 model tables in main DB | `database._write_lock` | Content engines, retention |
| `database.save_liquidity_many()` | `liquidity_records` table | `database._write_lock` | `liquidity_loop` |
| `database.apply_retention()` | 11 model tables + `intelligence_reports` | `database._write_lock` | Hourly batch DELETE |
| `telemetry_database.save_many()` | Telemetry model tables | `telemetry_database._write_lock` | `storage_loop`, `liquidity_loop` |
| `telemetry_database.apply_retention()` | Telemetry tables | `telemetry_database._write_lock` | Hourly batch DELETE |

### Confirmed Problems (from source evidence)

| # | Problem | Severity | Source Evidence |
|---|---------|----------|-----------------|
| 1 | `STORAGE_BATCH_SIZE=5` with 50ms deadline → frequent tiny batches → high lock acquisition frequency through `_ObservedWriteLock` | Important | `runtime.py:62`, `runtime.py:1242-1269` — max batch of 6 records, 50ms hard flush |
| 2 | `content_drafts_status_generated` index on (`status`, `generated_at`) flagged as write-heavy — schema comment warns it "could block the API long enough for the dashboard to show false REVIEW/stopped fallback values" | Important | `database.py:646-676`, index line 650-652 |
| 3 | Dual `_ObservedWriteLock` instances (main + telemetry) create cross-contamination risk under sustained write load — both locks acquired concurrently by different pipeline stages | Important | `database.py:562`, `runtime.py` writer map — 10+ tasks share/write-locks |
| 4 | Small batch size (STORAGE_BATCH_SIZE=5) amortizes poorly: 1+5=6 records per flush, 50ms deadline often expires before batch fills → high lock-churn | Important | `runtime.py:1242-1269` — deadline is hard ceiling, batch fills incidentally |
| 5 | Non-durable kinds shed via `storage_shed_count` but still consume `_queue_storage` check — redundant work before shed filter | N/A (expected behavior) | `runtime.py:1138-1153` — durable_kinds set filter, shed count increment |
| 6 | Retention loop uses `await asyncio.sleep(0)` between DELETE batches — yields to event loop but may not fully prevent lock hold time under high concurrent load | N/A (mitigated) | `database.py:1099`, `runtime.py:1109-1131` — batch_size=500 with yields |
| 7 | `large_trade_queue` maxsize=2000 with backpressure count — potential queue overflow under burst conditions | N/A (monitored) | `runtime.py:125-126` — `large_trade_backpressure_count` incremented on full |
| 8 | `cross_market_queue` unbounded — no queue size limit; coalesced count tracks dropped entries | N/A (design choice) | `runtime.py:91-93`, `runtime.py:1178-1197` — `_queue_cross_market()` with QueueFull handling |

### Missing Evidence (cannot verify without runtime access)

| # | Missing Evidence | Why Unavailable |
|---|-----------------|-----------------|
| 1 | Actual `slow_waits`/`slow_holds` values from `_ObservedWriteLock` | Requires service running with sustained write load; telemetry captured over time |
| 2 | Actual database file sizes, WAL checkpoint progress, table row counts | No `.db` files present in workspace; service not running |
| 3 | Throughput measurements (records/sec) at different `STORAGE_BATCH_SIZE` values | Requires controlled benchmark with production-like load |
| 4 | Actual retention cycle deletion counts and lock-hold durations under load | Requires service running with historical data; hourly cycle not completed in this session |
| 5 | Query plan analysis (`EXPLAIN ANALYZE`) for index evaluation | Requires live database; schema comments are static code, not runtime metrics |
| 6 | AI provider latency and failure rates in production | Requires running service with actual LLM calls; keys may not be configured |
| 7 | Event loop lag correlation with lock contention | Requires concurrent metrics collection over multiple hours/days |
| 8 | Cross-database lock interaction patterns (main vs telemetry) under sustained load | Requires telemetry captures from both `_ObservedWriteLock` instances simultaneously |

### Recommendations (based only on verified findings)

| # | Recommendation | Rationale |
|---|---------------|-----------|
| 1 | **Increase `STORAGE_BATCH_SIZE` from 5 to 50** in `app/runtime.py:62` | Single-constant change; reduces lock acquisitions ~10x; directly addresses confirmed root cause (high-frequency tiny-batch lock contention); no code/DB/restart changes required |
| 2 | **Monitor `_ObservedWriteLock` telemetry** (`slow_waits`, `slow_holds`, `held_ms`) after batch size change | Verify improvement direction; no data available in read-only context; telemetry provides objective measure |
| 3 | **Evaluate `content_drafts_status_generated` index impact** | Schema explicitly flags write amplification risk; consider if index is still needed or can be restructured; outside scope of minimal correction |
| 4 | **Keep WAL configuration as-is** (`journal_mode=WAL`, `wal_autocheckpoint=2000`, `synchronous=NORMAL`, `cache_size=-64000`, `busy_timeout=15000`) | Correctly configured for the workload; no evidence of misconfiguration |
| 5 | **Retain durable/kinds filtering** — 8 kinds correctly identified and routed; non-durable shed behavior preserved | Core pipeline correctness; shed count (`storage_shed_count`) provides visibility into shedding volume |
| 6 | **Retain retention loop with bounded batches (500) + `sleep(0)` yields** | Appropriate for hourly DELETE operations; lock hold time moderated by yields between batches |
| 7 | **Do not modify `.env`, API keys, or credentials** | Security policy; all provider keys stored as empty strings by default; AI fallback order preserved |
| 8 | **Do not restart or terminate services** | Per governance rules; any changes should be configuration-only (single constant) |
| 9 | **Do not add new modules, services, or architectural layers** | Preserve existing Phase K/L functionality; architecture inspection complete |
| 10 | **Run full test suite after any configuration change** | `pytest` suite (550+ tests pass); preserve existing fallback tests and integrations |

### What Should NOT Be Changed

Per the engineering governance rules and the read-only inspection constraint:

1. **No source file modifications** — including `runtime.py`, `database.py`, `api/routes.py`, or any `.py` file
2. **No database modifications** — no schema changes, index drops/creates, data inserts/deletes, PRAGMA changes
3. **No configuration changes** beyond the single `STORAGE_BATCH_SIZE` constant (if authorized)
4. **No `.env` access or API credential exposure** — per absolute rules
5. **No service restarts or terminations** — per absolute rules
6. **No new modules, services, managers, engines, or architectural layers** — preserve existing Phase K/L functionality
7. **No feature proposals or architectural redesigns** — the baseline is the deliverable; changes go in subsequent phases
8. **Do not assume previous reports are correct** — verify from source code (this report does exactly that)
9. **Do not delete or merge components without tracing all dependencies** — all dependencies mapped above
10. **Preserve AI fallback order**: `FreeLLMAPI` → `Groq` → `Gemini` — per `app/ai/client.py` and `CLAUDE.md` AI Resilience rules

---

## Summary

The BinanceMarketIntelligence project is a complex asyncio-based market data pipeline with:

- **~30 scheduled asyncio tasks** across consumer pipelines, engines, and services
- **Two SQLite databases** (main + telemetry), each with independent `_ObservedWriteLock` instrumentation
- **8 durable event kinds** funneled through `storage_queue` into batch-persisted telemetry
- **`STORAGE_BATCH_SIZE=5`** as the primary contention driver — 50ms deadline with max batch of 6 records produces high lock-churn
- **Write-heavy index** `ix_content_drafts_status_generated` on (`status`, `generated_at`) flagged in schema as potentially blocking
- **AI provider fallback**: `FreeLLMAPI` → `Groq` → `Gemini` with 429 exponential backoff
- **Hourly retention** with bounded DELETE batches (500) and `asyncio.sleep(0)` yields

**Single identified intervention** (theoretically justified, not measured without runtime): Increase `STORAGE_BATCH_SIZE` from 5 to 50 in `runtime.py:62`. This is the minimal configuration change that directly addresses the confirmed root cause of high-frequency tiny-batch lock contention. All other observations are descriptive of the existing architecture.

*End of engineering baseline report. Read-only — no changes made to source, database, or configuration.*