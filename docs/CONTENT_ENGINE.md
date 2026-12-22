# Content engine

## Existing workflow

The current code implements a content event detector and evidence builder, freshness/conflict/duplicate checks, a deterministic writer, editorial validation and quality scoring, review records, a Telegram review workflow, and a Square publisher. The runtime wires these services together and the dashboard contains event, draft, review, and publishing views. See `app/content_engine/`, `app/telegram_review/`, `app/square_publisher/`, `app/operations.py`, and `dashboard/app.py`.

The deterministic provider is the offline default. A configured provider name is not by itself proof that an external AI provider is implemented. Draft claims must remain bounded by the saved evidence and source timestamps.

## Required artifact lineage

Each publishable artifact should retain: originating event ID; evidence IDs and source timestamps; symbol/market/interval; chart/image IDs and hashes; template/provider and version; rendered text and hash; quality score with deductions; review actor and decision; approval timestamp; publish-attempt ID; and final platform ID/link when returned. Failures and ambiguous outcomes remain in history.

## Quality and review

Reject missing evidence, stale data, unsupported numbers, inconsistent chart text, copied/repetitive content, misleading certainty, and incomplete disclosures. Show each quality deduction with a reason. A low or unknown score must not be silently converted into a pass. Editing a draft invalidates its previous content hash and approval.

