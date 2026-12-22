from __future__ import annotations

from pydantic import BaseModel, Field


class ContentEngineConfig(BaseModel):
    enabled: bool = True
    scan_interval_seconds: float = Field(10, gt=0)
    maximum_market_data_age_seconds: int = 30
    maximum_derivatives_age_seconds: int = 60
    maximum_orderbook_age_seconds: int = 15
    maximum_cross_market_age_seconds: int = 30
    event_expiry_seconds: int = 300
    minimum_data_completeness: float = 90
    minimum_evidence_count: int = 3
    minimum_independent_sources: int = 2
    maximum_conflicting_evidence: int = 1
    minimum_event_score: float = 70
    minimum_confidence_score: float = 65
    minimum_baseline_samples: int = 12
    duplicate_topic_cooldown_minutes: int = 120
    same_symbol_cooldown_minutes: int = 30
    material_score_change_required: float = 15
    material_price_change_required_percent: float = 1.0
    calculation_version: str = "content-3.1.0"
