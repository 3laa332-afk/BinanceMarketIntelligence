from __future__ import annotations

from datetime import timedelta
from hashlib import sha256

from app.content_engine.config import ContentEngineConfig
from app.content_engine.models import MarketContentEvent


class DuplicateDetector:
    def __init__(self, config: ContentEngineConfig) -> None:
        self.config = config

    def fingerprint(self, event: MarketContentEvent) -> str:
        groups = sorted({e.source_group for e in event.evidence if e.relation == "supports"})
        zone = event.metadata.get("key_price_zone", "none")
        bucket = int(event.event_time.timestamp() // (self.config.same_symbol_cooldown_minutes * 60))
        raw = f"{event.symbol}|{event.market}|{event.event_type}|{event.direction}|{zone}|{','.join(groups)}|{bucket}|{event.calculation_version}"
        return sha256(raw.encode()).hexdigest()

    def is_duplicate(self, event: MarketContentEvent, previous: MarketContentEvent | None) -> bool:
        if previous is None or previous.symbol != event.symbol or previous.market != event.market or previous.event_type != event.event_type:
            return False
        if event.event_time - previous.event_time > timedelta(minutes=self.config.duplicate_topic_cooldown_minutes):
            return False
        if event.direction != previous.direction:
            return False
        if abs(event.event_score - previous.event_score) >= self.config.material_score_change_required:
            return False
        old_price = previous.metadata.get("price")
        new_price = event.metadata.get("price")
        if old_price and new_price and abs(new_price / old_price - 1) * 100 >= self.config.material_price_change_required_percent:
            return False
        return self.fingerprint(event) == self.fingerprint(previous)
