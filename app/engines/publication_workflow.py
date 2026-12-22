from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.engines.content_writer import ContentDraft
from app.engines.visual_generator import VisualAnalysis
from app.financial_terms import ContentType, PublicationStatus

log = logging.getLogger(__name__)


class Platform(StrEnum):
    TELEGRAM = "telegram"
    SQUARE = "square"
    TWITTER = "twitter"
    DISCORD = "discord"
    WEB = "web"


class ReviewDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_CHANGES = "request_changes"
    SCHEDULE = "schedule"


@dataclass
class ReviewRecord:
    review_id: str
    reviewer_id: str
    decision: ReviewDecision
    notes: str
    timestamp: datetime
    changes_requested: list[str] = field(default_factory=list)


@dataclass
class ScheduledPost:
    schedule_id: str
    workflow_id: str
    platform: Platform
    scheduled_time: datetime
    content: str
    media: list[dict[str, Any]] = field(default_factory=list)
    status: str = "pending"


@dataclass
class PublicationWorkflow:
    workflow_id: str
    draft: ContentDraft
    visual: VisualAnalysis | None = None
    status: PublicationStatus = PublicationStatus.DRAFT
    current_reviewer: str | None = None
    reviews: list[ReviewRecord] = field(default_factory=list)
    scheduled_posts: list[ScheduledPost] = field(default_factory=list)
    published_posts: dict[Platform, dict[str, Any]] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    approved_at: datetime | None = None
    published_at: datetime | None = None
    rejected_at: datetime | None = None
    rejection_reason: str | None = None
    expires_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class PublicationWorkflowManager:
    """نظام سير عمل النشر - إدارة المسودات من الإنشاء للنشر."""
    
    # حالات الانتقال المسموحة
    STATUS_TRANSITIONS = {
        PublicationStatus.DRAFT: [PublicationStatus.PENDING_REVIEW, PublicationStatus.REJECTED, PublicationStatus.EXPIRED],
        PublicationStatus.PENDING_REVIEW: [PublicationStatus.APPROVED, PublicationStatus.REJECTED, PublicationStatus.DRAFT, PublicationStatus.EXPIRED],
        PublicationStatus.APPROVED: [PublicationStatus.PUBLISHED, PublicationStatus.SCHEDULED, PublicationStatus.REJECTED, PublicationStatus.EXPIRED],
        PublicationStatus.SCHEDULED: [PublicationStatus.PUBLISHED, PublicationStatus.REJECTED, PublicationStatus.EXPIRED],
        PublicationStatus.PUBLISHED: [PublicationStatus.EXPIRED],
        PublicationStatus.REJECTED: [PublicationStatus.DRAFT, PublicationStatus.EXPIRED],
        PublicationStatus.EXPIRED: [],
    }
    
    # أوقات انتهاء الصلاحية الافتراضية (بالساعات)
    DEFAULT_EXPIRY_HOURS = {
        ContentType.DAILY_TECHNICAL: 24,
        ContentType.WEEKLY_MARKET: 168,  # أسبوع
        ContentType.COIN_ANALYSIS: 72,
        ContentType.MARKET_INTELLIGENCE: 48,
        ContentType.TRADE_OPPORTUNITY: 12,
        ContentType.RISK_WARNING: 6,
        ContentType.LIQUIDITY_REPORT: 24,
        ContentType.WHALE_MOVEMENT: 12,
        ContentType.DERIVATIVES_ANALYSIS: 24,
        ContentType.EDUCATIONAL: 720,  # شهر
    }
    
    def __init__(self, default_expiry_hours: dict[ContentType, int] | None = None):
        self.workflows: dict[str, PublicationWorkflow] = {}
        self.expiry_hours = default_expiry_hours or self.DEFAULT_EXPIRY_HOURS
        self.reviewers: set[str] = set()
    
    def create_workflow(
        self,
        draft: ContentDraft,
        visual: VisualAnalysis | None = None,
        reviewer: str | None = None,
        expires_in_hours: int | None = None,
    ) -> PublicationWorkflow:
        """إنشاء سير عمل نشر جديد."""
        workflow_id = uuid.uuid4().hex[:12]
        
        if expires_in_hours is None:
            expires_in_hours = self.expiry_hours.get(draft.content_type, 24)
        
        expires_at = datetime.now(UTC) + timedelta(hours=expires_in_hours)
        
        workflow = PublicationWorkflow(
            workflow_id=workflow_id,
            draft=draft,
            visual=visual,
            status=PublicationStatus.DRAFT,
            current_reviewer=reviewer,
            expires_at=expires_at,
        )
        
        # تحديث حالة المسودة
        draft.status = PublicationStatus.DRAFT
        
        self.workflows[workflow_id] = workflow
        log.info("Created workflow %s for draft %s (%s)", workflow_id, draft.draft_id, draft.content_type.value)
        
        return workflow
    
    def submit_for_review(
        self,
        workflow_id: str,
        reviewer: str,
    ) -> PublicationWorkflow | None:
        """إرسال للمراجعة."""
        workflow = self.workflows.get(workflow_id)
        if not workflow:
            log.warning("Workflow %s not found", workflow_id)
            return None
        
        if not self._can_transition(workflow.status, PublicationStatus.PENDING_REVIEW):
            log.warning("Cannot transition from %s to PENDING_REVIEW", workflow.status.value)
            return None
        
        workflow.status = PublicationStatus.PENDING_REVIEW
        workflow.current_reviewer = reviewer
        workflow.draft.status = PublicationStatus.PENDING_REVIEW
        workflow.updated_at = datetime.now(UTC)
        
        self.reviewers.add(reviewer)
        log.info("Workflow %s submitted for review by %s", workflow_id, reviewer)
        
        return workflow
    
    def review(
        self,
        workflow_id: str,
        reviewer: str,
        decision: ReviewDecision,
        notes: str = "",
        changes_requested: list[str] | None = None,
    ) -> PublicationWorkflow | None:
        """تسجيل قرار المراجعة."""
        workflow = self.workflows.get(workflow_id)
        if not workflow:
            return None
        
        if workflow.current_reviewer != reviewer:
            log.warning("Reviewer mismatch: expected %s, got %s", workflow.current_reviewer, reviewer)
            return None
        
        if workflow.status != PublicationStatus.PENDING_REVIEW:
            log.warning("Workflow not in review state: %s", workflow.status.value)
            return None
        
        review_record = ReviewRecord(
            review_id=uuid.uuid4().hex[:8],
            reviewer_id=reviewer,
            decision=decision,
            notes=notes,
            timestamp=datetime.now(UTC),
            changes_requested=changes_requested or [],
        )
        
        workflow.reviews.append(review_record)
        
        if decision == ReviewDecision.APPROVE:
            return self._approve_workflow(workflow)
        elif decision == ReviewDecision.REJECT:
            return self._reject_workflow(workflow, notes)
        elif decision == ReviewDecision.REQUEST_CHANGES:
            return self._request_changes(workflow, notes, changes_requested or [])
        elif decision == ReviewDecision.SCHEDULE:
            return self._schedule_workflow(workflow)
        
        return workflow
    
    def _approve_workflow(self, workflow: PublicationWorkflow) -> PublicationWorkflow:
        workflow.status = PublicationStatus.APPROVED
        workflow.draft.status = PublicationStatus.APPROVED
        workflow.approved_at = datetime.now(UTC)
        workflow.current_reviewer = None
        workflow.updated_at = datetime.now(UTC)
        log.info("Workflow %s approved", workflow.workflow_id)
        return workflow
    
    def _reject_workflow(self, workflow: PublicationWorkflow, reason: str) -> PublicationWorkflow:
        workflow.status = PublicationStatus.REJECTED
        workflow.draft.status = PublicationStatus.REJECTED
        workflow.rejected_at = datetime.now(UTC)
        workflow.rejection_reason = reason
        workflow.current_reviewer = None
        workflow.updated_at = datetime.now(UTC)
        log.info("Workflow %s rejected: %s", workflow.workflow_id, reason)
        return workflow
    
    def _request_changes(
        self,
        workflow: PublicationWorkflow,
        notes: str,
        changes: list[str],
    ) -> PublicationWorkflow:
        workflow.status = PublicationStatus.DRAFT
        workflow.draft.status = PublicationStatus.DRAFT
        workflow.draft.review_notes = notes
        workflow.current_reviewer = None
        workflow.updated_at = datetime.now(UTC)
        log.info("Workflow %s returned for changes: %s", workflow.workflow_id, changes)
        return workflow
    
    def _schedule_workflow(self, workflow: PublicationWorkflow) -> PublicationWorkflow:
        workflow.status = PublicationStatus.SCHEDULED
        workflow.draft.status = PublicationStatus.SCHEDULED
        workflow.updated_at = datetime.now(UTC)
        log.info("Workflow %s scheduled for publishing", workflow.workflow_id)
        return workflow
    
    def schedule_post(
        self,
        workflow_id: str,
        platform: Platform,
        scheduled_time: datetime,
        content: str | None = None,
        media: list[dict[str, Any]] | None = None,
    ) -> ScheduledPost | None:
        """جدولة نشر على منصة."""
        workflow = self.workflows.get(workflow_id)
        if not workflow:
            return None
        
        if workflow.status not in (PublicationStatus.APPROVED, PublicationStatus.SCHEDULED):
            log.warning("Workflow %s not in approved/scheduled state", workflow_id)
            return None
        
        schedule_id = uuid.uuid4().hex[:12]
        
        post_content = content or workflow.draft.content
        
        scheduled = ScheduledPost(
            schedule_id=schedule_id,
            workflow_id=workflow_id,
            platform=platform,
            scheduled_time=scheduled_time,
            content=post_content,
            media=media or [],
        )
        
        workflow.scheduled_posts.append(scheduled)
        workflow.status = PublicationStatus.SCHEDULED
        workflow.updated_at = datetime.now(UTC)
        
        log.info("Scheduled post %s for workflow %s on %s at %s", schedule_id, workflow_id, platform.value, scheduled_time)
        
        return scheduled
    
    def publish(
        self,
        workflow_id: str,
        platform: Platform,
        post_id: str,
        post_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PublicationWorkflow | None:
        """تسجيل نشر فعلي."""
        workflow = self.workflows.get(workflow_id)
        if not workflow:
            return None
        
        # إزالة من المجدولة
        workflow.scheduled_posts = [
            p for p in workflow.scheduled_posts
            if not (p.platform == platform and p.schedule_id == post_id)
        ]
        
        # تسجيل النشر
        workflow.published_posts[platform] = {
            "post_id": post_id,
            "post_url": post_url,
            "published_at": datetime.now(UTC).isoformat(),
            "metadata": metadata or {},
        }
        
        workflow.draft.status = PublicationStatus.PUBLISHED
        workflow.draft.published_at = datetime.now(UTC)
        workflow.draft.platform_post_id = post_id
        
        if workflow.status != PublicationStatus.PUBLISHED:
            workflow.status = PublicationStatus.PUBLISHED
            workflow.published_at = datetime.now(UTC)
        
        workflow.updated_at = datetime.now(UTC)
        
        log.info("Workflow %s published on %s (post_id: %s)", workflow_id, platform.value, post_id)
        
        return workflow
    
    def expire_workflow(self, workflow_id: str) -> PublicationWorkflow | None:
        """إلغاء صلاحية سير العمل."""
        workflow = self.workflows.get(workflow_id)
        if not workflow:
            return None
        
        workflow.status = PublicationStatus.EXPIRED
        workflow.draft.status = PublicationStatus.EXPIRED
        workflow.updated_at = datetime.now(UTC)
        
        log.info("Workflow %s expired", workflow_id)
        return workflow
    
    def check_expired(self) -> list[PublicationWorkflow]:
        """فحص وإنهاء سير العمل المنتهية الصلاحية."""
        now = datetime.now(UTC)
        expired = []
        
        for workflow in self.workflows.values():
            if workflow.expires_at and workflow.expires_at <= now:
                if workflow.status not in (PublicationStatus.PUBLISHED, PublicationStatus.EXPIRED):
                    self.expire_workflow(workflow.workflow_id)
                    expired.append(workflow)
        
        return expired
    
    def get_workflow(self, workflow_id: str) -> PublicationWorkflow | None:
        return self.workflows.get(workflow_id)
    
    def get_workflows_by_status(self, status: PublicationStatus) -> list[PublicationWorkflow]:
        return [w for w in self.workflows.values() if w.status == status]
    
    def get_workflows_by_draft(self, draft_id: str) -> list[PublicationWorkflow]:
        return [w for w in self.workflows.values() if w.draft.draft_id == draft_id]
    
    def get_pending_reviews(self, reviewer: str | None = None) -> list[PublicationWorkflow]:
        workflows = [w for w in self.workflows.values() if w.status == PublicationStatus.PENDING_REVIEW]
        if reviewer:
            workflows = [w for w in workflows if w.current_reviewer == reviewer]
        return workflows
    
    def get_scheduled_posts(self, platform: Platform | None = None, before: datetime | None = None) -> list[ScheduledPost]:
        posts = []
        for workflow in self.workflows.values():
            for post in workflow.scheduled_posts:
                if platform and post.platform != platform:
                    continue
                if before and post.scheduled_time > before:
                    continue
                posts.append(post)
        return sorted(posts, key=lambda p: p.scheduled_time)
    
    def get_published_posts(self, platform: Platform | None = None) -> list[dict[str, Any]]:
        posts = []
        for workflow in self.workflows.values():
            for plat, data in workflow.published_posts.items():
                if platform and plat != platform:
                    continue
                posts.append({
                    "workflow_id": workflow.workflow_id,
                    "platform": plat.value,
                    "draft_id": workflow.draft.draft_id,
                    "symbol": workflow.draft.symbol,
                    **data,
                })
        return sorted(posts, key=lambda p: p.get("published_at", ""), reverse=True)
    
    def _can_transition(self, from_status: PublicationStatus, to_status: PublicationStatus) -> bool:
        return to_status in self.STATUS_TRANSITIONS.get(from_status, [])
    
    def get_statistics(self) -> dict[str, Any]:
        """إحصائيات سير العمل."""
        stats = {
            "total": len(self.workflows),
            "by_status": {},
            "by_content_type": {},
            "by_platform": {},
            "reviewers": len(self.reviewers),
            "avg_review_time": None,
        }
        
        for status in PublicationStatus:
            stats["by_status"][status.value] = len(self.get_workflows_by_status(status))
        
        for workflow in self.workflows.values():
            ct = workflow.draft.content_type.value
            stats["by_content_type"][ct] = stats["by_content_type"].get(ct, 0) + 1
            
            for plat in workflow.published_posts:
                p = plat.value
                stats["by_platform"][p] = stats["by_platform"].get(p, 0) + 1
        
        # متوسط وقت المراجعة
        review_times = []
        for w in self.workflows.values():
            if w.approved_at and w.created_at:
                review_times.append((w.approved_at - w.created_at).total_seconds() / 3600)
        if review_times:
            stats["avg_review_time"] = sum(review_times) / len(review_times)
        
        return stats


def create_workflow_manager() -> PublicationWorkflowManager:
    return PublicationWorkflowManager()


__all__ = [
    "Platform",
    "PublicationWorkflow",
    "PublicationWorkflowManager",
    "ReviewDecision",
    "ReviewRecord",
    "ScheduledPost",
    "create_workflow_manager",
]