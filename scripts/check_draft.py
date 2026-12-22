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
        result = await session.execute(select(ContentDraftRecord).where(ContentDraftRecord.draft_id == 'draft-ea7d5555d03e4edea46ebfe9d6da5277'))
        drafts = result.scalars().all()
        for d in drafts:
            payload = json.loads(d.payload)
            print('=== DRAFT DETAILS ===')
            print(f'draft_id: {payload.get("draft_id")}')
            print(f'status: {payload.get("status")}')
            print(f'symbol: {payload.get("symbol")}')
            print(f'event_type: {payload.get("event_type")}')
            print(f'headline: {payload.get("headline")}')
            print(f'has final_rendered_text: {"final_rendered_text" in payload}')
            print(f'has trade_scenario: {"trade_scenario" in payload}')
            if payload.get('trade_scenario'):
                print(f'trade_scenario: {payload["trade_scenario"]}')
            if payload.get('final_rendered_text'):
                text = payload['final_rendered_text']
                print(f'final_text preview: {text[:500]}')
    await db.engine.dispose()

asyncio.run(check())