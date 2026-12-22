from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

INTELLIGENCE_CALCULATION_VERSION = "3.1.5"


class EvidenceAvailability(StrEnum):
    AVAILABLE = "available"
    WARMING_UP = "warming_up"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"
    NOT_SUBSCRIBED = "not_subscribed"


class EvidenceDirection(StrEnum):
    BUYING_PRESSURE = "buying_pressure"
    SELLING_PRESSURE = "selling_pressure"
    UPWARD = "upward"
    DOWNWARD = "downward"
    NEUTRAL = "neutral"
    MIXED = "mixed"
    UNCLEAR = "unclear"


class EvidenceRelation(StrEnum):
    CONFIRMS = "confirms"
    CONTRADICTS = "contradicts"
    NEUTRAL = "neutral"
    INSUFFICIENT = "insufficient"
    NOT_APPLICABLE = "not_applicable"


class TradeFlowGroupContext(BaseModel):
    delta_significant: bool | None = None
    delta_baseline_ready: bool = False
    delta_direction: EvidenceDirection = EvidenceDirection.UNCLEAR
    delta_window: str | None = None
    cvd_direction: EvidenceDirection = EvidenceDirection.UNCLEAR
    cvd_window: str | None = None
    freshness: str = "غير متاح"
    snapshot_generated_at: datetime | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    first_trade_time: datetime | None = None
    last_trade_time: datetime | None = None


class EvidenceItem(BaseModel):
    evidence_id: str
    evidence_group_id: str
    correlation_group: str | None = None
    symbol: str
    market_type: str
    category: str
    metric_name: str
    display_name_ar: str = ""
    raw_value: float | int | None = None
    formatted_value: str
    unit: str | None = None
    baseline_value: float | None = None
    deviation: float | None = None
    window: str | None = None
    comparison_window: str | None = None
    comparison_value: float | None = None
    window_compatible: bool | None = None
    window_mismatch_reason: str | None = None
    price_move_bps: float | None = None
    spread_bps: float | None = None
    tick_size_bps: float | None = None
    rolling_noise_bps: float | None = None
    price_noise_floor_bps: float | None = None
    price_move_significant: bool | None = None
    significance_reason: str | None = None
    delta_value_usdt: float | None = None
    delta_baseline: float | None = None
    delta_mad: float | None = None
    delta_robust_z: float | None = None
    delta_significant: bool | None = None
    delta_significance_reason: str | None = None
    baseline_ready: bool | None = None
    group_context: TradeFlowGroupContext | None = None
    observed_at: datetime
    source_event_time: datetime | None = None
    freshness_seconds: float | None = None
    last_market_event_age_seconds: float | None = None
    window_end_age_seconds: float | None = None
    snapshot_age_seconds: float | None = None
    readiness: str
    engine_status: str = "running"
    sample_status: str = "ready"
    evidence_status: str = "available"
    source_status: str = "available"
    valid_for_reading: bool = False
    wait_can_improve: bool = False
    availability: EvidenceAvailability
    expected_update_interval: float | None = None
    stale_after: float | None = None
    age_ratio: float | None = None
    freshness_status: str = "غير متاح"
    quality: float | None = Field(default=None, ge=0, le=100)
    strength: float = Field(ge=0, le=100)
    direction: EvidenceDirection
    relation_to_observed_move: EvidenceRelation
    explanation_ar: str
    limitation_ar: str
    source_name: str
    source_reference: str
    calculation_version: str


class EducationalScore(BaseModel):
    key: str
    label_ar: str
    value: float | None = Field(default=None, ge=0, le=100)
    readiness: str
    explanation_ar: str
    breakdown: list[dict[str, Any]] = Field(default_factory=list)
    independent_groups: int = 0
    coverage: float = Field(default=0, ge=0, le=100)
    quality: float | None = Field(default=None, ge=0, le=100)
    not_computed_reason_ar: str | None = None
    evidence_alignment: str = "غير محسوب"
    observed_strength: float | None = Field(default=None, ge=0)
    observed_strength_label_ar: str = "غير محسوبة"


class SymbolIntelligenceReport(BaseModel):
    report_id: str
    symbol: str
    requested_market: str
    generated_at: datetime
    snapshot_generated_at: datetime | None = None
    cache_created_at: datetime | None = None
    cache_ttl_seconds: float = 1.0
    calculation_version: str
    report_source: str = "generated"
    snapshot_fingerprint: str
    overall_readiness: str
    data_completeness: float
    completeness_breakdown: dict[str, Any] = Field(default_factory=dict)
    completeness_explanation_ar: list[str] = Field(default_factory=list)
    data_quality: float | None = None
    executive_summary_ar: str = ""
    data_limitations: list[str] = Field(default_factory=list)
    market_status: str
    observed_price_move: dict[str, Any]
    sections: dict[str, Any]
    scores: list[EducationalScore]
    supporting_evidence: list[EvidenceItem]
    contradicting_evidence: list[EvidenceItem]
    neutral_evidence: list[EvidenceItem]
    missing_evidence: list[EvidenceItem]
    structural_risks: list[str]
    questions_for_user: list[str]
    conditions_to_monitor: list[str]
    invalidation_of_current_reading: list[str]
    glossary_items: dict[str, str]
    limitations: list[str]
    source_timestamps: dict[str, datetime | None]
    invariant_violations: list[str] = Field(default_factory=list)
