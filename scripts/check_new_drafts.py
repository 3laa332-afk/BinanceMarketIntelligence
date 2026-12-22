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
        # Check the two new drafts
        for draft_id in ['draft-97000e0d0bf64c8e963b27be9e9a320c', 'draft-7706bb47435e4ca397a307e5b5efa7b0']:
            result = await session.execute(select(ContentDraftRecord).where(ContentDraftRecord.draft_id == draft_id))
            drafts = result.scalars().all()
            for d in drafts:
                payload = json.loads(d.payload)
                print(f'=== {draft_id} ===')
                print(f'status: {payload.get("status")}')
                print(f'symbol: {payload.get("symbol")}')
                print(f'event_type: {payload.get("event_type")}')
                print(f'headline: {payload.get("headline")}')
                if payload.get('trade_scenario'):
                    print(f'trade_scenario: {payload["trade_scenario"]}')
                if payload.get('final_rendered_text'):
                    text = payload['final_rendered_text']
                    print(f'final_text preview: {text[:500]}')
    await db.engine.dispose()

asyncio.run(check())