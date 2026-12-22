from __future__ import annotations

import asyncio
import json
from datetime import datetime

from sqlalchemy import func, insert, select, update

from app.content_engine.models import MarketContentEvent
from app.storage.database import (
    ContentEventConflictRecord,
    ContentEventEvidenceRecord,
    ContentEventRecord,
    ContentEventScoreBreakdownRecord,
)


class ContentEventRepository:
    PERSIST_BATCH_SIZE = 1

    def __init__(self, database) -> None:
        self.database = database

    @staticmethod
    def _rows(event: MarketContentEvent, fingerprint: str) -> list:
        payload = event.model_dump(
            mode="json", exclude={"evidence", "score_breakdown", "conflicts"}
        )
        rows = [
            ContentEventRecord(
                event_id=event.event_id,
                symbol=event.symbol,
                market=event.market,
                event_type=event.event_type.value,
                direction=event.direction,
                status=event.status,
                event_score=event.event_score,
                detected_at=event.detected_at,
                event_time=event.event_time,
                calculation_version=event.calculation_version,
                fingerprint=fingerprint,
                payload=json.dumps(payload, ensure_ascii=False),
            )
        ]
        rows.extend(
            ContentEventEvidenceRecord(
                evidence_id=e.evidence_id,
                event_id=event.event_id,
                source_group=e.source_group,
                relation=e.relation,
                observed_at=e.observed_at,
                calculation_version=e.calculation_version,
                payload=e.model_dump_json(),
            )
            for e in event.evidence
        )
        rows.extend(
            ContentEventScoreBreakdownRecord(
                event_id=event.event_id,
                score_key=score.key,
                value=score.value,
                payload=score.model_dump_json(),
            )
            for score in event.score_breakdown
        )
        rows.extend(
            ContentEventConflictRecord(
                event_id=event.event_id,
                evidence_id=conflict.evidence_id,
                penalty=conflict.penalty,
                payload=conflict.model_dump_json(),
            )
            for conflict in event.conflicts
        )
        return rows

    async def save(self, event: MarketContentEvent, fingerprint: str) -> bool:
        rows = self._rows(event, fingerprint)
        async with self.database._write_lock, self.database.sessions() as session:
            if await session.scalar(
                select(ContentEventRecord.id).where(
                    ContentEventRecord.event_id == event.event_id
                )
            ):
                return False
            session.add_all(rows)
            await session.commit()
        return True

    async def save_many(self, events: list[tuple[MarketContentEvent, str]]) -> int:
        """Persist a scan in small transactions after preparing rows without a lock."""
        if not events:
            return 0
        prepared = {}
        for event, fingerprint in events:
            if event.event_id not in prepared:
                prepared[event.event_id] = self._rows(event, fingerprint)
        items = list(prepared.items())
        saved = 0
        for start in range(0, len(items), self.PERSIST_BATCH_SIZE):
            batch = items[start : start + self.PERSIST_BATCH_SIZE]
            event_ids = [event_id for event_id, _ in batch]
            async with self.database._write_lock, self.database.sessions() as session:
                existing = set(
                    await session.scalars(
                        select(ContentEventRecord.event_id).where(
                            ContentEventRecord.event_id.in_(event_ids)
                        )
                    )
                )
                rows = [
                    row
                    for event_id, event_rows in batch
                    if event_id not in existing
                    for row in event_rows
                ]
                if rows:
                    for model in (
                        ContentEventRecord,
                        ContentEventEvidenceRecord,
                        ContentEventScoreBreakdownRecord,
                        ContentEventConflictRecord,
                    ):
                        mappings = [
                            {
                                column.key: getattr(row, column.key)
                                for column in model.__table__.columns
                                if not column.primary_key
                            }
                            for row in rows
                            if isinstance(row, model)
                        ]
                        if mappings:
                            await session.execute(insert(model), mappings)
                    await session.commit()
                    saved += len(batch) - len(existing)
            await asyncio.sleep(0)
        return saved

    async def list(self, **filters):
        limit = min(int(filters.pop("limit", 100)), 500)
        offset = max(int(filters.pop("offset", 0)), 0)
        query = select(ContentEventRecord)
        for name in ("symbol", "event_type", "status", "direction"):
            if filters.get(name): query = query.where(getattr(ContentEventRecord, name) == filters[name])
        if filters.get("event_types"):
            query = query.where(ContentEventRecord.event_type.in_(filters["event_types"]))
        if filters.get("minimum_score") is not None: query = query.where(ContentEventRecord.event_score >= filters["minimum_score"])
        if filters.get("from_time"): query = query.where(ContentEventRecord.detected_at >= filters["from_time"])
        if filters.get("to_time"): query = query.where(ContentEventRecord.detected_at <= filters["to_time"])
        if filters.get("exclude_event_ids"):
            query = query.where(
                ContentEventRecord.event_id.not_in(filters["exclude_event_ids"])
            )
        async with self.database.sessions() as session:
            rows = (
                await session.scalars(
                    query.order_by(
                        ContentEventRecord.detected_at.desc(),
                        ContentEventRecord.event_score.desc(),
                    ).offset(offset).limit(limit)
                )
            ).all()
        items = []
        for row in rows:
            item = json.loads(row.payload)
            item["status"] = row.status
            items.append(item)
        return items

    async def get(self, event_id: str):
        async with self.database.sessions() as session:
            row = await session.scalar(select(ContentEventRecord).where(ContentEventRecord.event_id == event_id))
        if not row:
            return None
        item = json.loads(row.payload)
        item["status"] = row.status
        return item

    async def evidence(self, event_id: str):
        async with self.database.sessions() as session:
            rows = (await session.scalars(select(ContentEventEvidenceRecord).where(ContentEventEvidenceRecord.event_id == event_id))).all()
        return [json.loads(row.payload) for row in rows]

    async def score_breakdown(self, event_id: str):
        async with self.database.sessions() as session:
            rows = (await session.scalars(select(ContentEventScoreBreakdownRecord).where(
                ContentEventScoreBreakdownRecord.event_id == event_id))).all()
        return [json.loads(row.payload) for row in rows]

    async def conflicts(self, event_id: str):
        async with self.database.sessions() as session:
            rows = (await session.scalars(select(ContentEventConflictRecord).where(
                ContentEventConflictRecord.event_id == event_id))).all()
        return [json.loads(row.payload) for row in rows]

    async def stats(self):
        async with self.database.sessions() as session:
            total = await session.scalar(select(func.count()).select_from(ContentEventRecord))
            accepted = await session.scalar(select(func.count()).select_from(ContentEventRecord).where(ContentEventRecord.status == "accepted"))
        return {"total": total or 0, "accepted": accepted or 0}

    async def expire_before(
        self, cutoff: datetime, batch_size: int = 50
    ) -> int | None:
        if self.database._write_lock.locked():
            return None
        async with self.database.sessions() as session:
            ids = (
                await session.scalars(
                    select(ContentEventRecord.id)
                    .where(
                        ContentEventRecord.status == "accepted",
                        ContentEventRecord.detected_at < cutoff,
                    )
                    .order_by(ContentEventRecord.detected_at)
                    .limit(max(1, min(batch_size, 50)))
                )
            ).all()
        if not ids or self.database._write_lock.locked():
            return 0 if not ids else None
        async with self.database._write_lock, self.database.sessions() as session:
            result = await session.execute(
                update(ContentEventRecord)
                .where(
                    ContentEventRecord.id.in_(ids),
                    ContentEventRecord.status == "accepted",
                    ContentEventRecord.detected_at < cutoff,
                )
                .values(status="expired")
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return result.rowcount or 0
