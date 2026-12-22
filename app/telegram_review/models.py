from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ReviewStatus(StrEnum):
    PENDING = "pending"
    VIEWED = "viewed"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"
    DEFERRED = "deferred"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    INVALIDATED = "invalidated"


class ReviewDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REGENERATE = "regenerate"
    DEFER = "defer"
    SELECT_PREFERRED = "select_preferred"


class ContentReview(BaseModel):
    review_id: str
    draft_id: str
    event_id: str
    reviewer_user_id: int | None = None
    reviewer_chat_id: int | None = None
    review_status: ReviewStatus = ReviewStatus.PENDING
    requested_style: str | None = None
    requested_length: str | None = None
    decision: ReviewDecision | None = None
    decision_reason: str | None = None
    created_at: datetime
    reviewed_at: datetime | None = None
    expires_at: datetime
    source_draft_generated_at: datetime
    source_event_time: datetime
    source_age_at_review: float | None = None
    draft_version: str
    writer_version: str
    calculation_version: str
    callback_nonce: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApprovalResult(BaseModel):
    accepted: bool
    status: ReviewStatus
    message: str
    idempotent: bool = False
