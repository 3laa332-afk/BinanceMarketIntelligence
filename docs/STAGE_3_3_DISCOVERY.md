# Stage 3.3 discovery

## Findings

The project has a send-only `TelegramNotifier` used by legacy market alerts. It has no polling, webhook, command handlers, allowlist, callback authentication, or review state. It can be reused only at the HTTP transport level; review messages need a separate bounded polling client and lifecycle. The backend lifecycle is owned by `MarketRuntime`; Streamlit is a separate process and must never start polling. The official launcher verifies the existing PIDs/ports and starts one backend and one dashboard.

Stage 3.2 persists immutable draft payloads, facts, quality breakdowns, violations, preferred selection, writer/calculation versions, and event linkage. Stage 3.1 provides current event/evidence/conflict state for approval rechecks. Database evolution is additive through SQLAlchemy `create_all`.

## Risks and controls

- Multiple polling instances would consume the same updates. Exactly one `TelegramReviewService` is created by `MarketRuntime`; an in-process singleton lock prevents a second active poller. Streamlit and API requests never own polling.
- Authorization requires both explicit user and chat allowlists; chat ID alone is insufficient. Unauthorized attempts are counted/audited without draft data.
- Callback data uses a compact action, review ID token, nonce and version; nonce is unique, expiring, single-decision, and bound to user/chat/review/draft version.
- Approval rechecks draft/event age, current event score/confidence/conflicts, draft hash/version, facts, factual/compliance scores and supersession. The decision and draft review status update share one database transaction and are idempotent.
- Queue selection is bounded/rate-limited and never sends all existing drafts.

## Files

New: `app/telegram_review/*`, five additive review tables, stage 3.3 tests, and stage 3.3/security/workflow documentation. Modified: settings/environment example, runtime lifecycle, writer statuses/repository, API routes, Streamlit, and README.

## Plan

Implement models/config/security/formatting, repository and approval gate, queue/polling/handlers, lifecycle/API/UI, then unit/integration tests and an official live gate when valid Telegram credentials and authorized test identities are available.

## Explicitly unchanged

WebSocket ingestion, queues, order-book sequencing, stage 3.1 detection/scoring, stage 3.2 facts/templates, existing tables/endpoints, Binance Square, publishing, scheduling, authentication to Binance, recommendations, and trading are not changed.
