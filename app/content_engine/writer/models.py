from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field


class WritingStyle(StrEnum):
    PROFESSIONAL_ANALYTICAL = "PROFESSIONAL_ANALYTICAL"
    ENGAGING = "ENGAGING"
    PROFESSIONAL_HUMOR = "PROFESSIONAL_HUMOR"
    EDUCATIONAL_SATIRE = "EDUCATIONAL_SATIRE"
    URGENT_BRIEF = "URGENT_BRIEF"
    STORYTELLING = "STORYTELLING"
    NEUTRAL_MARKET_UPDATE = "NEUTRAL_MARKET_UPDATE"


class DraftLength(StrEnum):
    SHORT = "SHORT"
    MEDIUM = "MEDIUM"
    LONG = "LONG"


class PostFormat(StrEnum):
    ANALYSIS = "analysis"
    QUESTION = "question"
    EXPLAINER = "explainer"
    STORY = "story"
    QUICK_BRIEF = "quick_brief"


class DraftStatus(StrEnum):
    GENERATED = "generated"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    STALE = "stale"
    FACT_CHECK_FAILED = "fact_check_failed"
    COMPLIANCE_FAILED = "compliance_failed"
    SUPERSEDED = "superseded"
    AWAITING_REVIEW = "awaiting_review"
    UNDER_REVIEW = "under_review"
    APPROVED_FOR_PUBLISHING = "approved_for_publishing"
    REJECTED_BY_REVIEWER = "rejected_by_reviewer"
    REVISION_REQUESTED = "revision_requested"
    REVIEW_EXPIRED = "review_expired"


class DraftFact(BaseModel):
    fact_id: str
    draft_id: str
    source_event_id: str
    source_evidence_id: str
    fact_type: str
    display_value: str
    raw_value: float | None
    unit: str
    source_time: datetime
    freshness_seconds: float | None
    wording_used: str = ""
    verification_status: str = "verified"


class WritingContext(BaseModel):
    event_id: str
    symbol: str
    market: str
    event_type: str
    direction: str
    strength: float
    confidence: float
    severity: str
    freshness: str
    supporting: list[dict[str, Any]] = Field(default_factory=list)
    conflicting: list[dict[str, Any]] = Field(default_factory=list)
    unavailable: list[str] = Field(default_factory=list)
    top_facts: list[DraftFact] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    uncertainty: str
    suggested_style: WritingStyle
    forbidden_words: list[str] = Field(default_factory=list)
    allowed_symbols: list[str] = Field(default_factory=list)


class QualityBreakdown(BaseModel):
    factual_score: float
    completeness_score: float
    readability_score: float
    engagement_score: float
    style_fit_score: float
    originality_score: float
    compliance_score: float
    uncertainty_handling_score: float
    quality_score: float


class EditorialEvidence(BaseModel):
    evidence_id: str
    fact_type: str
    display_name: str
    display_value: str
    raw_value: float | None
    unit: str
    source_group: str
    source_time: datetime
    contribution_score: float
    reliability_score: float
    relation: str
    direction: str = "unknown"


class EditorialContext(BaseModel):
    event_id: str
    symbol: str
    market: str
    event_type: str
    event_description_ar: str
    event_score: float
    confidence: float
    severity: str
    novelty: float
    freshness: str
    direction: str = "unknown"
    selected_evidence: list[EditorialEvidence]
    supporting_evidence: list[EditorialEvidence]
    conflicting_evidence: list[EditorialEvidence]
    unavailable_evidence: list[str]
    primary_insight: str
    secondary_insight: str
    uncertainty: str
    market_narrative: str
    content_angle: str
    suitable_styles: list[WritingStyle]
    unsuitable_styles: list[WritingStyle]
    allowed_numerical_facts: list[str]
    forbidden_claims: list[str]
    recent_content_history: list[str] = Field(default_factory=list)
    event_metadata: dict[str, Any] = Field(default_factory=dict)


class ContentStrategy(BaseModel):
    worthy: bool
    content_angle: str
    primary_insight: str
    secondary_insight: str
    style: WritingStyle
    length: DraftLength
    humor_allowed: bool
    mention_conflict: bool
    reason: str
    post_format: PostFormat = PostFormat.ANALYSIS


class EditorialClosing(BaseModel):
    closing_text: str
    closing_fingerprint: str
    closing_similarity: float
    reason: str
    source_context: dict[str, Any] = Field(default_factory=dict)


class EditorialOpening(BaseModel):
    opening_text: str
    opening_fingerprint: str
    opening_similarity: float
    opening_reason: str
    source_context: dict[str, Any] = Field(default_factory=dict)
    highest_matching_draft_id: str | None = None
    highest_matching_text_excerpt: str = ""


class ContentDraft(BaseModel):
    draft_id: str
    event_id: str
    symbol: str
    market: str
    event_type: str
    language: str = "ar"
    selected_style: WritingStyle
    length: DraftLength
    headline: str
    hook: str
    body: str
    closing: str
    hashtags: list[str]
    full_text: str
    quality_score: float
    factual_score: float
    readability_score: float
    engagement_score: float
    compliance_score: float
    humor_level: int = Field(0, ge=0, le=3)
    confidence_wording: str
    generated_at: datetime
    source_event_time: datetime
    age_at_generation: float
    status: DraftStatus
    rejection_reasons: list[str] = Field(default_factory=list)
    calculation_version: str
    writer_version: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    final_rendered_text: str = ""
    final_rendered_hash: str = ""
    editorial_provider: str = ""
    editorial_version: str = ""
    content_angle: str = ""
    post_format: PostFormat = PostFormat.ANALYSIS
    selected_evidence_ids: list[str] = Field(default_factory=list)
    similarity_score: float = 0.0
    opening_similarity_warning: bool = False
    closing_similarity_warning: bool = False
    opening_rebuilt: bool = False
    closing_rebuilt: bool = False
    full_text_similarity_rejected: bool = False
    opening_fingerprint: str = ""
    opening_similarity: float = 0.0
    opening_reason: str = ""
    opening_source_context: dict[str, Any] = Field(default_factory=dict)
    closing_fingerprint: str = ""
    closing_similarity: float = 0.0
    closing_reason: str = ""
    closing_source_context: dict[str, Any] = Field(default_factory=dict)
    humor_used: bool = False
    final_unicode_check: bool = False
    trade_scenario: dict[str, Any] | None = None
    facts: list[DraftFact] = Field(default_factory=list, exclude=True)
    quality_breakdown: QualityBreakdown | None = Field(None, exclude=True)
    violations: list[str] = Field(default_factory=list, exclude=True)


class WriterProvider(Protocol):
    def generate(
        self, context: WritingContext, style: WritingStyle, constraints: dict[str, Any]
    ) -> dict[str, Any]: ...
