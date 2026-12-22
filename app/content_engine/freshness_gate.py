from datetime import UTC, datetime

from app.content_engine.config import ContentEngineConfig


class FreshnessGate:
    def __init__(self, config: ContentEngineConfig) -> None:
        self.config = config

    def evaluate(self, source_group: str, source_time: datetime | None, now: datetime | None = None) -> tuple[str, float | None]:
        if source_time is None:
            return "unavailable", None
        now = now or datetime.now(UTC)
        if source_time.tzinfo is None:
            source_time = source_time.replace(tzinfo=UTC)
        age = max(0.0, (now - source_time).total_seconds())
        limit = {
            "derivatives": self.config.maximum_derivatives_age_seconds,
            "orderbook": self.config.maximum_orderbook_age_seconds,
            "cross_market": self.config.maximum_cross_market_age_seconds,
        }.get(source_group, self.config.maximum_market_data_age_seconds)
        return ("fresh" if age <= limit else "stale"), age
