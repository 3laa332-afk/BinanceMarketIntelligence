# Binance Square publishing guide

## Compatibility status

The repository has an internal Square publisher and text rendering flow. Before extending or relying on it, compare `app/square_publisher/` and `app/square_publisher/publish_utf8.mjs` with the official Binance `square-post` skill: https://github.com/binance/binance-skills-hub/tree/main/skills/binance/square-post . The skill source checked on 2026-12-04 describes official scripts for text, image, article, and video publishing, with media upload/polling owned by those scripts. This repository's existing bridge must not be assumed to implement all those modes or to be compatible merely because it can publish text.

The checked official skill says normal posting should use its scripts rather than hand-coded API requests. It supports text-only posts, image posts with up to four images, long articles with an optional cover, and video posts with a generated cover frame. It requires Node.js 18+, `ffmpeg`/`ffprobe` for video, and a Square OpenAPI credential supplied through the documented environment variable or credential file. It also documents that a 504 can occur after submission; such outcomes need reconciliation and must not trigger a blind duplicate retry.

## Safe operating workflow

1. Generate a draft from current evidence and retain provenance.
2. Render the exact final text/media and show it to the reviewer.
3. Check freshness, quality, policy, content hash, event fingerprint, and prior publish attempts.
4. Require explicit approval before queuing or publishing.
5. Execute through the verified official script flow and record the request/result without logging credentials.
6. On an ambiguous timeout, mark the outcome unknown and reconcile before retrying.
7. Save the platform ID/link when returned and keep failed/cancelled attempts.

The Square publishing credential is separate from any Binance trading credential. This platform is read-only for trading and must never submit orders.

