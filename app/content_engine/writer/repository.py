from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.storage.database import (
    ContentDraftFactRecord,
    ContentDraftQualityRecord,
    ContentDraftRecord,
    ContentDraftViolationRecord,
    ContentPhraseHistoryRecord,
    ContentPublishRecord,
)

from .engine import fingerprint


class ContentDraftRepository:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def _display_payload(row: ContentDraftRecord) -> dict:
        """Project persisted draft fields into the API view without mutating storage."""
        return json.loads(row.payload) | {
            "draft_id": row.draft_id,
            "event_id": row.event_id,
            "symbol": row.symbol,
            "selected_style": row.selected_style,
            "status": row.status,
            "preferred": bool(row.preferred),
            "writer_version": row.writer_version,
            "calculation_version": row.calculation_version,
            "generated_at": row.generated_at.isoformat(),
        }

    async def save(self, draft, preferred=True):
        draft_row = ContentDraftRecord(
            draft_id=draft.draft_id,
            event_id=draft.event_id,
            symbol=draft.symbol,
            selected_style=draft.selected_style.value,
            status=draft.status.value,
            preferred=int(preferred),
            writer_version=draft.writer_version,
            calculation_version=draft.calculation_version,
            generated_at=draft.generated_at,
            payload=draft.model_dump_json(),
        )
        fact_rows = [
            ContentDraftFactRecord(
                fact_id=f.fact_id,
                draft_id=draft.draft_id,
                event_id=draft.event_id,
                evidence_id=f.source_evidence_id,
                payload=f.model_dump_json(),
            )
            for f in draft.facts
        ]
        quality_row = (
            ContentDraftQualityRecord(
                draft_id=draft.draft_id,
                payload=draft.quality_breakdown.model_dump_json(),
            )
            if draft.quality_breakdown
            else None
        )
        violation_rows = [
            ContentDraftViolationRecord(
                draft_id=draft.draft_id,
                violation=violation,
                created_at=datetime.now(UTC),
            )
            for violation in draft.violations
        ]
        phrase_rows = [
            ContentPhraseHistoryRecord(
                symbol=draft.symbol,
                phrase_type=kind,
                fingerprint=fingerprint(value),
                text_value=value,
                used_at=draft.generated_at,
            )
            for kind, value in (
                ("headline", draft.headline),
                ("opening", draft.hook),
                ("closing", draft.closing),
            )
        ]
        async with self.database._write_lock, self.database.sessions() as session:
            if preferred:
                await session.execute(
                    update(ContentDraftRecord)
                    .where(ContentDraftRecord.event_id == draft.event_id)
                    .values(preferred=0)
                )
            session.add(draft_row)
            session.add_all(fact_rows + violation_rows + phrase_rows)
            if quality_row:
                session.add(quality_row)
            await session.commit()

    async def list(self, limit=100, offset=0, status=None, symbol=None, event_type=None,
                   generated_after=None):
        query = select(ContentDraftRecord)
        if status:
            query = query.where(ContentDraftRecord.status == status)
        if symbol:
            query = query.where(ContentDraftRecord.symbol == symbol.upper())
        if generated_after:
            query = query.where(ContentDraftRecord.generated_at >= generated_after)
        async with self.database.sessions() as session:
            rows = (
                await session.scalars(
                    query
                    .order_by(ContentDraftRecord.generated_at.desc())
                    .offset(max(0, offset))
                    .limit(min(limit, 500))
                )
            ).all()
        items = [self._display_payload(r) for r in rows]
        return [item for item in items if not event_type or item.get("event_type") == event_type]

    async def editorial_history(self, limit=50) -> dict:
        # Similarity is meant to protect the visible feed. Comparing against
        # dozens of expired/unpublished drafts exhausts every deterministic
        # variation and can leave AUTO without content for hours. Keep recent
        # viable drafts plus the latest actually published posts.
        history_limit = min(limit, 12)
        recent_cutoff = datetime.now(UTC) - timedelta(minutes=30)
        async with self.database.sessions() as session:
            drafts = (
                await session.scalars(
                    select(ContentDraftRecord)
                    .where(
                        ContentDraftRecord.status.in_([
                            "accepted", "approved_for_publishing"
                        ]),
                        ContentDraftRecord.generated_at >= recent_cutoff,
                    )
                    .order_by(ContentDraftRecord.generated_at.desc())
                    .limit(history_limit)
                )
            ).all()
            published = (
                await session.scalars(
                    select(ContentPublishRecord)
                    .where(ContentPublishRecord.status == "published")
                    .order_by(ContentPublishRecord.published_at.desc())
                    .limit(history_limit)
                )
            ).all()
        return {
            "drafts": [json.loads(row.payload) | {"symbol": row.symbol} for row in drafts],
            "published": [json.loads(row.payload) for row in published],
        }

    async def get(self, draft_id):
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(ContentDraftRecord).where(ContentDraftRecord.draft_id == draft_id)
            )
        return self._display_payload(row) if row else None

    async def facts(self, draft_id):
        async with self.database.sessions() as session:
            rows = (
                await session.scalars(
                    select(ContentDraftFactRecord).where(
                        ContentDraftFactRecord.draft_id == draft_id
                    )
                )
            ).all()
        return [json.loads(r.payload) for r in rows]

    async def quality(self, draft_id):
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(ContentDraftQualityRecord).where(
                    ContentDraftQualityRecord.draft_id == draft_id
                )
            )
        return json.loads(row.payload) if row else None

    async def event_has_style(self, event_id, style):
        async with self.database.sessions() as session:
            return bool(
                await session.scalar(
                    select(ContentDraftRecord.id).where(
                        ContentDraftRecord.event_id == event_id,
                        ContentDraftRecord.selected_style == style,
                    )
                )
            )

    async def event_has_draft(self, event_id):
        """Bounded existence check used by the scanner to prevent event duplicates."""
        async with self.database.sessions() as session:
            return bool(
                await session.scalar(
                    select(ContentDraftRecord.id)
                    .where(ContentDraftRecord.event_id == event_id)
                    .limit(1)
                )
            )

    async def latest_for_event(self, event_id):
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(ContentDraftRecord)
                .where(ContentDraftRecord.event_id == event_id)
                .order_by(ContentDraftRecord.generated_at.desc())
                .limit(1)
            )
        return self._display_payload(row) if row else None

    async def event_ids_with_drafts(self, event_ids):
        """Return draft-backed event IDs in one indexed lookup."""
        event_ids = set(event_ids)
        if not event_ids:
            return set()
        async with self.database.sessions() as session:
            return set(
                await session.scalars(
                    select(ContentDraftRecord.event_id).where(
                        ContentDraftRecord.event_id.in_(event_ids)
                    )
                )
            )
