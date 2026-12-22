from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select, update

from app.storage.database import (
    ContentDraftQualityRecord,
    ContentDraftRecord,
    ContentReviewActionRecord,
    ContentReviewFailureRecord,
    ContentReviewNotificationRecord,
    ContentReviewRecord,
    DraftEditorAuditRecord,
)

from .models import ContentReview, ReviewStatus


def masked(value: int) -> str:
    text = str(value)
    return "*" * max(0, len(text) - 3) + text[-3:]


class ReviewRepository:
    def __init__(self, database):
        self.database = database

    async def create(self, review: ContentReview):
        async with self.database._write_lock, self.database.sessions() as session:
            existing = await session.scalar(
                select(ContentReviewRecord.id).where(
                    ContentReviewRecord.draft_id == review.draft_id,
                    ContentReviewRecord.status.in_(["pending", "viewed", "deferred"]),
                )
            )
            if existing:
                return False
            session.add(
                ContentReviewRecord(
                    review_id=review.review_id,
                    short_id=review.review_id.removeprefix("review-")[:10],
                    draft_id=review.draft_id,
                    event_id=review.event_id,
                    status=review.review_status.value,
                    callback_nonce=review.callback_nonce,
                    created_at=review.created_at,
                    expires_at=review.expires_at,
                    payload=review.model_dump_json(),
                )
            )
            await session.execute(
                update(ContentDraftRecord)
                .where(ContentDraftRecord.draft_id == review.draft_id)
                .values(status="awaiting_review")
            )
            await session.commit()
            return True

    async def get(self, review_id=None, short_id=None):
        query = select(ContentReviewRecord)
        query = (
            query.where(ContentReviewRecord.review_id == review_id)
            if review_id
            else query.where(ContentReviewRecord.short_id == short_id)
        )
        async with self.database.sessions() as session:
            row = await session.scalar(query)
        if not row:
            return None
        payload = json.loads(row.payload)
        payload["review_status"] = row.status
        return ContentReview(**payload)

    async def active_for_draft(self, draft_id: str) -> ContentReview | None:
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(ContentReviewRecord)
                .where(
                    ContentReviewRecord.draft_id == draft_id,
                    ContentReviewRecord.status.in_(["pending", "viewed", "deferred"]),
                )
                .order_by(ContentReviewRecord.created_at.desc())
            )
        if not row:
            return None
        payload = json.loads(row.payload)
        payload["review_status"] = row.status
        return ContentReview(**payload)

    async def list(self, status=None, limit=100, offset=0, statuses=None):
        query = select(ContentReviewRecord)
        if status:
            query = query.where(ContentReviewRecord.status == status)
        elif statuses:
            query = query.where(ContentReviewRecord.status.in_(statuses))
        async with self.database.sessions() as session:
            rows = (
                await session.scalars(
                    query.order_by(ContentReviewRecord.created_at.desc())
                    .offset(max(offset, 0)).limit(min(limit, 500))
                )
            ).all()
        return [json.loads(r.payload) | {"review_status": r.status} for r in rows]

    async def pending_count(self):
        async with self.database.sessions() as session:
            return int(
                await session.scalar(
                    select(func.count())
                    .select_from(ContentReviewRecord)
                    .where(ContentReviewRecord.status.in_(["pending", "viewed", "deferred"]))
                )
                or 0
            )

    async def expire_due(self, batch_size: int = 25) -> int:
        now = datetime.now(UTC)
        limit = max(1, min(batch_size, 25))
        statuses = ("pending", "viewed", "deferred")
        rows = []
        async with self.database.sessions() as session:
            for status in statuses:
                status_rows = (
                    await session.execute(
                        select(
                            ContentReviewRecord.review_id,
                            ContentReviewRecord.draft_id,
                            ContentReviewRecord.expires_at,
                        )
                        .where(
                            ContentReviewRecord.status == status,
                            ContentReviewRecord.expires_at < now,
                        )
                        .order_by(
                            ContentReviewRecord.expires_at,
                            ContentReviewRecord.review_id,
                        )
                        .limit(limit)
                    )
                ).all()
                rows.extend(status_rows)
        rows.sort(key=lambda row: (row.expires_at, row.review_id))
        rows = rows[:limit]
        if not rows:
            return 0
        review_ids = [row.review_id for row in rows]
        draft_ids = list({row.draft_id for row in rows})
        async with self.database._write_lock, self.database.sessions() as session:
            await session.execute(
                update(ContentReviewRecord)
                .where(
                    ContentReviewRecord.review_id.in_(review_ids),
                    ContentReviewRecord.status.in_(statuses),
                )
                .values(status=ReviewStatus.EXPIRED.value)
                .execution_options(synchronize_session=False)
            )
            await session.execute(
                update(ContentDraftRecord)
                .where(
                    ContentDraftRecord.draft_id.in_(draft_ids),
                    ContentDraftRecord.status.in_(["awaiting_review", "under_review"]),
                )
                .values(status="review_expired")
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return len(review_ids)

    async def expire_reviews(self, review_ids: list[str]) -> int:
        if not review_ids:
            return 0
        async with self.database._write_lock, self.database.sessions() as session:
            rows = (
                await session.scalars(
                    select(ContentReviewRecord).where(
                        ContentReviewRecord.review_id.in_(review_ids),
                        ContentReviewRecord.status.in_(["pending", "viewed", "deferred"]),
                    )
                )
            ).all()
            draft_ids = [row.draft_id for row in rows]
            for row in rows:
                row.status = ReviewStatus.EXPIRED.value
            if draft_ids:
                await session.execute(
                    update(ContentDraftRecord)
                    .where(
                        ContentDraftRecord.draft_id.in_(draft_ids),
                        ContentDraftRecord.status.in_(["awaiting_review", "under_review"]),
                    )
                    .values(status="review_expired")
                )
            await session.commit()
            return len(rows)

    async def decide(
        self,
        review: ContentReview,
        draft_status: str,
        user_id: int,
        chat_id: int,
        action: str,
        reason=None,
    ):
        async with self.database._write_lock, self.database.sessions() as session:
            row = await session.scalar(
                select(ContentReviewRecord).where(ContentReviewRecord.review_id == review.review_id)
            )
            if not row:
                return False
            if row.status == review.review_status.value and review.review_status in {
                ReviewStatus.APPROVED,
                ReviewStatus.REJECTED,
            }:
                return True
            if row.status not in {"pending", "viewed", "deferred"}:
                return False
            now = datetime.now(UTC)
            review.reviewed_at = now
            review.reviewer_user_id = user_id
            review.reviewer_chat_id = chat_id
            review.decision = action
            review.decision_reason = reason
            row.status = review.review_status.value
            row.payload = review.model_dump_json()
            draft = await session.scalar(
                select(ContentDraftRecord).where(ContentDraftRecord.draft_id == review.draft_id)
            )
            if not draft:
                return False
            payload = json.loads(draft.payload)
            payload["status"] = draft_status
            draft.status = draft_status
            draft.payload = json.dumps(payload, ensure_ascii=False)
            session.add(
                ContentReviewActionRecord(
                    action_id=f"action-{uuid4().hex}",
                    review_id=review.review_id,
                    action=action,
                    user_id=str(user_id),
                    chat_id=str(chat_id),
                    created_at=now,
                    payload=json.dumps({"reason": reason}, ensure_ascii=False),
                )
            )
            await session.commit()
            return True

    async def set_preferred(self, event_id, draft_id):
        async with self.database._write_lock, self.database.sessions() as session:
            await session.execute(
                update(ContentDraftRecord)
                .where(ContentDraftRecord.event_id == event_id)
                .values(preferred=0)
            )
            await session.execute(
                update(ContentDraftRecord)
                .where(ContentDraftRecord.draft_id == draft_id)
                .values(preferred=1)
            )
            await session.commit()

    async def save_editor_content(
        self, review: ContentReview, draft_payload: dict, quality_payload: dict
    ) -> None:
        async with self.database._write_lock, self.database.sessions() as session:
            review_row = await session.scalar(
                select(ContentReviewRecord).where(
                    ContentReviewRecord.review_id == review.review_id,
                    ContentReviewRecord.status.in_(["pending", "viewed", "deferred"]),
                )
            )
            draft_row = await session.scalar(
                select(ContentDraftRecord).where(
                    ContentDraftRecord.draft_id == review.draft_id
                )
            )
            quality_row = await session.scalar(
                select(ContentDraftQualityRecord).where(
                    ContentDraftQualityRecord.draft_id == review.draft_id
                )
            )
            if not review_row or not draft_row or not quality_row:
                raise ValueError("review_not_editable")
            draft_row.payload = json.dumps(draft_payload, ensure_ascii=False)
            draft_row.status = "awaiting_review"
            quality_row.payload = json.dumps(quality_payload, ensure_ascii=False)
            review_row.payload = review.model_dump_json()
            await session.commit()

    async def notification(self, review_id, chat_id, status):
        async with self.database._write_lock, self.database.sessions() as session:
            session.add(
                ContentReviewNotificationRecord(
                    review_id=review_id,
                    chat_id=str(chat_id),
                    status=status,
                    created_at=datetime.now(UTC),
                )
            )
            await session.commit()

    async def failure(self, reason, user_id=0, chat_id=0):
        async with self.database._write_lock, self.database.sessions() as session:
            session.add(
                ContentReviewFailureRecord(
                    reason=reason,
                    user_id_masked=masked(user_id),
                    chat_id_masked=masked(chat_id),
                    created_at=datetime.now(UTC),
                )
            )
            await session.commit()

    async def editor_audit(self, draft_id: str, draft_version: str, text_hash: str,
                           text: str, accepted: bool, safe_error_code: str | None):
        async with self.database._write_lock, self.database.sessions() as session:
            session.add(DraftEditorAuditRecord(
                audit_id=f"editor-{uuid4().hex}", draft_id=draft_id,
                draft_version=draft_version, final_rendered_hash=text_hash,
                accepted=int(accepted), safe_error_code=safe_error_code,
                created_at=datetime.now(UTC),
                payload=json.dumps({"final_rendered_text": text}, ensure_ascii=False),
            ))
            await session.commit()

    async def stats(self):
        async with self.database.sessions() as session:
            rows = (
                await session.execute(
                    select(ContentReviewRecord.status, func.count()).group_by(
                        ContentReviewRecord.status
                    )
                )
            ).all()
            notifications = await session.scalar(
                select(func.count())
                .select_from(ContentReviewNotificationRecord)
                .where(ContentReviewNotificationRecord.status == "sent")
            )
        return {**{k: v for k, v in rows}, "notifications_sent": notifications or 0}
