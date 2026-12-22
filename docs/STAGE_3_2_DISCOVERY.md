# Stage 3.2 discovery

## Existing contracts reused

- `app/content_engine/models.py`: `MarketContentEvent`, the fifteen `EventType` values, `EvidenceItem`, `EventConflict`, and score components.
- `app/content_engine/repository.py`: persisted event, evidence, conflict, and score-breakdown access.
- `app/storage/database.py`: additive SQLAlchemy metadata migration style (`create_all`) and the shared async write lock.
- `app/content_engine/service.py`: the isolated stage 3.1 scanner and its accepted/fresh/readiness contracts.
- `app/api/routes.py`, `app/runtime.py`, and `dashboard/app.py`: API, lifecycle, and Streamlit extension points.

The writer consumes only persisted `accepted` events with `ready` readiness, fresh evidence, the original score/confidence, conflicts, and calculation version. It does not recalculate market metrics.

## Planned files

New: `app/content_engine/writer/*`, the six stage 3.2 reference documents, and writer tests. Modified: database models, settings/example environment, runtime lifecycle, API routes, dashboard, and README.

## Safety design

- A per-draft fact registry is built only from fresh, available evidence. Numeric tokens in output must resolve to registered display values; otherwise consistency validation rejects the draft.
- Compliance rejects trading commands, LONG/SHORT language, guarantees, targets/stops, unsupported causality, insider claims, inappropriate humor, and excessive text reuse.
- Conflicting evidence is retained in context, forces uncertainty wording, and is never described as supporting evidence. Unavailable or stale evidence is a warning, never a current fact.
- The deterministic provider is default and offline. Any optional provider is disabled unless explicitly configured; no secrets or raw feeds are logged or sent.

## Execution plan

1. Add models/configuration and additive tables.
2. Implement context/fact registry, style/variation/template generation, guards, consistency, and transparent quality scoring.
3. Add repository/service, preview-only API, isolated runtime task, and Streamlit preview.
4. Add unit/integration tests and documentation, run the full suite, then run and document the requested live gate.

## Explicitly unchanged

WebSocket ingestion, queues, order-book sequencing, batching/coalescing, event detection/scoring, existing tables/endpoints, Telegram, Binance Square, authentication, publishing, trading, and recommendations are not changed.
