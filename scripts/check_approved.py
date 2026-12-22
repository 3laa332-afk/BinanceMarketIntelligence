#!/usr/bin/env python3
import asyncio
import json
from app.config import Settings
from app.storage.database import Database
from app.storage.database import ContentDraftRecord
from sqlalchemy import select

async def check():
    settings = Settings()
    db = Database(settings.database_url)
    async with db.sessions() as session:
        for draft_id in ['draft-a01921ef47984aa88e5b01681b7aeb0b', 'draft-6290210863004324a524e78c7c2740f4']:
            result = await session.execute(select(ContentDraftRecord).where(ContentDraftRecord.draft_id == draft_id))
            drafts = result.scalars().all()
            for d in drafts:
                payload = json.loads(d.payload)
                print(f'=== {draft_id} ===')
                print(f'status in payload: {payload.get("status")}')
                print(f'status column: {d.status}')
                print(f'symbol: {payload.get("symbol")}')
                print(f'event_type: {payload.get("event_type")}')
                print(f'headline: {payload.get("headline")}')
    await db.engine.dispose()

asyncio.run(check())