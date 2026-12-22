# Stage 3.3 implementation

Stage 3.3 adds an isolated, disable-safe Telegram human-review service. `MarketRuntime` is the sole polling lifecycle owner; Streamlit and request handlers never poll. Polling starts only when a token and both explicit user/chat allowlists exist. A process-local ownership guard keeps the instance count at one.

The service ranks fresh eligible drafts, caps pending reviews and notification volume, applies symbol/type cooldowns, creates a single recommended review per draft, and sends HTML-escaped chunked previews. Commands are `/start`, `/reviews`, `/approved`, `/rejected`, `/writer_status`, and `/help`. Inline callbacks support approval, rejection, regeneration, evidence/facts, preferred selection, and deferral. There is deliberately no publishing command or endpoint.

Approval rechecks age, event changes/conflicts, verified facts, factual/compliance scores, draft hash/version and supersession, then commits review action and `approved_for_publishing` state atomically. That status means ready for a future stage, never published.
