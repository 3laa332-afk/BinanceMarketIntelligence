# Telegram review security

Both `TELEGRAM_ALLOWED_USER_IDS` and `TELEGRAM_ALLOWED_CHAT_IDS` must match. Unauthorized messages/callbacks receive no draft data and create masked failure records. Callback payloads contain only action, ten-character review reference, eight-character nonce and version, staying below 64 bytes. The server binds these back to the stored full review, nonce, expiry, draft version and status. Decisions are idempotent and audited.

Tokens come only from environment settings, use secret-free representations, and are never stored in review tables or logs. No filesystem paths, stack traces, database errors, Binance credentials, trade controls, or publishing controls are exposed.
