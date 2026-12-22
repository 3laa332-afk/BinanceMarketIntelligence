from dataclasses import dataclass, field


@dataclass(frozen=True)
class TelegramReviewConfig:
    enabled: bool = True
    token: str = field(default="", repr=False)
    allowed_user_ids: frozenset[int] = frozenset()
    allowed_chat_ids: frozenset[int] = frozenset()
    maximum_draft_age_seconds: int = 300
    maximum_event_age_seconds: int = 300
    maximum_score_change: float = 10
    maximum_confidence_change: float = 10
    invalidate_on_new_conflict: bool = True
    review_expiry_minutes: int = 15
    maximum_pending_reviews: int = 5
    maximum_notifications_per_hour: int = 6
    maximum_messages_per_minute: int = 10
    maximum_callbacks_per_minute_per_user: int = 30
    maximum_regenerations_per_event: int = 5
    minimum_quality_score: float = 82
    minimum_engagement_score: float = 70
    minimum_originality_score: float = 75
    minimum_event_score: float = 75
    minimum_confidence_score: float = 70
    scan_interval_seconds: float = 10

    @property
    def active(self) -> bool:
        return bool(self.enabled and self.token and self.allowed_user_ids and self.allowed_chat_ids)
