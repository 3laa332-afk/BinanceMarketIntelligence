# Project audit

**Audited:** 2026-12-04 (Asia/Riyadh)  
**Scope:** source tree, configuration, API routes, runtime wiring, dashboard, existing docs, and current test suite. The live process and SQLite databases are treated as user data; this audit does not mutate them.

## Existing platform

The project is a Python 3.11+ application built around FastAPI, asyncio, SQLAlchemy/SQLite, Pydantic, and a Streamlit dashboard. Runtime code is in `app/`; the single dashboard entry point is `dashboard/app.py`. The collector is explicitly read-only and connects to public Binance Spot and USD-M Futures market data.

Implemented areas include:

- Public REST/WebSocket collection, normalization, symbol universe selection, bounded queues, local order-book synchronization, trade flow, liquidity, derivatives, liquidations, cross-market analysis, and evidence fusion.
- Content event detection, evidence/freshness/conflict/duplicate gates, deterministic draft generation, editorial and compliance checks, content review, Telegram review, runtime operations settings, and publish history/analytics.
- A Binance Square publisher service, final text renderer, approval checks, duplicate checks, cooldown/rate controls, and publish-attempt persistence.
- A large Arabic RTL dashboard with live market, intelligence, content-event, draft, review, publishing, analytics, and system sections.
- Existing Windows start/stop/restart/status scripts, `.env.example`, an architecture note, and stage-specific docs.

## Important gaps verified in source

- There is no dedicated Chart Studio or historical kline REST endpoint. Runtime candles are collected for monitored streams, but the project has no complete historical chart builder with EMA/RSI/MACD/VWAP/ATR, levels, signal provenance, or PNG export.
- There is no News Intelligence source connector or persisted news-impact workflow.
- There is no Image Studio, editorial calendar, or standalone trading research journal with immutable outcome scoring. Some adjacent functionality exists (content analytics, reports, and publish records), but it does not satisfy those modules.
- The writer provider boundary exists, but the default is deterministic. The optional `llm` setting is not evidence of a production LLM integration; configuration and implementation must be checked before enabling it.
- The current Square implementation is a Python subprocess bridge (`app/square_publisher/publish_utf8.mjs`) and must be checked against the official Binance skill before further integration. The official skill currently documents Node scripts for text, image/article, and video posts; it forbids hand-coded normal posting requests and has materially different media/authentication behavior. The existing integration must not be described as supporting those media formats or as officially aligned without a compatibility update and verified tests.
- Existing audit notes and README describe historical states and must not be used as proof of current runtime health. The local databases are active files and can change while the service runs.
- The workspace does not contain a `.git` directory, so Git status/history cannot be used to establish a baseline.
- A read-only request to the local `/health` endpoint timed out during this audit; live local runtime health was therefore not verified.

## Safety and data handling

No Binance trading/order APIs or order models were found in the inspected runtime path. Public market collection is read-only. Square credentials are separate from Binance trading credentials. Never print `.env` or credential file contents. Do not run cleanup, VACUUM, migration, or database replacement against the live SQLite files without a backup and an explicit maintenance window.

## Next implementation order

1. Reconcile Square publishing with the official skill and add a dry-run/media capability matrix before any new publishing path.
2. Build an evidence-backed Chart Studio using validated public klines, explicit source timestamps, and no-signal states when inputs are stale or insufficient.
3. Add durable analysis snapshots and immutable outcome evaluation before reporting prediction accuracy.
4. Add news only with named source, canonical URL, publication/event timestamps, deduplication, and observed market-reaction windows.
5. Add image generation as a local, clearly labeled renderer first; keep generated illustration distinct from data-derived charts.
6. Connect these workflows to dashboard navigation and review gates only after API contracts and persistence are in place.

