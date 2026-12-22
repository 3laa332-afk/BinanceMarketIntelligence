# Telegram review architecture

`TelegramReviewService` owns queue selection, bounded long polling and update routing. `TelegramBot` is a minimal Bot API transport with no token logging. `AuthorizationGuard` requires user and chat allowlists. `ReviewRepository` owns additive storage and transactional decisions. Formatters escape HTML, split long messages below Telegram limits, and expose compact evidence/facts rather than raw payloads.

Failures are contained: HTTP errors mark Telegram disconnected, pause briefly, retain reviews/drafts, and never terminate the backend or stage 3.1/3.2 loops. Historical drafts are not flooded after recovery because freshness, pending caps, rate limits and cooldowns still apply.
