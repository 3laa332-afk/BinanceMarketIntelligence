# Stage 3.2 implementation

Stage 3.2 adds an isolated `ContentWriterService` scan task. It reads persisted accepted stage 3.1 events, rechecks eligibility and age, builds a constrained context and fact registry, selects a deterministic style, generates a preview, validates it, scores it, and stores it. Failures are contained in writer metrics and do not stop the backend.

The additive tables are `content_drafts`, `content_draft_facts`, `content_draft_quality_breakdown`, `content_draft_violations`, and `content_phrase_history`. One preferred draft is maintained per event while multiple style variants remain supported. API routes are read/preview/generate only; there is no publishing route.

The Streamlit tab **مسودات المنشورات** lists quality/provenance fields and opens the full preview, facts, violations, and writer version. It contains no send or publish control.
