# Content fact registry

Every displayed numeric fact records its draft, source event/evidence, type, raw/display value, unit, source time, freshness, wording, and verification state. Only fresh, available evidence is registered. The consistency checker extracts every numeric token from generated prose and rejects tokens that do not exactly resolve to a registered display value. Stale and unavailable evidence may be noted only as limitations.
