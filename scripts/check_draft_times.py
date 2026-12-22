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
            d = result.scalar_one_or_none()
            if d:
                payload = json.loads(d.payload)
                print(f'{draft_id}: generated_at={payload.get("generated_at")}, factual_score={payload.get("factual_score")}, compliance_score={payload.get("compliance_score")}')
    await db.engine.dispose()

asyncio.run(check())