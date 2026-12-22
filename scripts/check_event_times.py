#!/usr/bin/env python3
import asyncio
import json
from app.config import Settings
from app.storage.database import Database
from app.storage.database import ContentDraftRecord, ContentEventRecord
from sqlalchemy import select

async def check():
    settings = Settings()
    db = Database(settings.database_url)
    async with db.sessions() as session:
        for draft_id in ['draft-a01921ef47984aa88e5b01681b7aeb0b', 'draft-6290210863004324a524e78c7c2740f4']:
            result = await session.execute(select(ContentDraftRecord).where(ContentDraftRecord.draft_id == draft_id))
            d = result.scalar_one_or_none()
            if d:
                payload = json.loads(d.payload)
                event_id = payload.get('event_id')
                print(f'{draft_id}: event_id={event_id}')
                if event_id:
                    result2 = await session.execute(select(ContentEventRecord).where(ContentEventRecord.event_id == event_id))
                    e = result2.scalar_one_or_none()
                    if e:
                        epayload = json.loads(e.payload)
                        print(f'  event: event_time={epayload.get("event_time")}, status={e.status}')
                    else:
                        print(f'  event: NOT FOUND')
    await db.engine.dispose()

asyncio.run(check())