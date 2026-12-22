#!/usr/bin/env python3
import asyncio
from app.config import Settings
from app.runtime import MarketRuntime

async def main():
    settings = Settings()
    runtime = MarketRuntime(settings)
    runtime.square_publisher.max_age = 3600
    await runtime.database.initialize()
    
    target_ids = [
        'draft-a01921ef47984aa88e5b01681b7aeb0b',
        'draft-6290210863004324a524e78c7c2740f4'
    ]
    # Clear publish records first
    async with runtime.database.sessions() as s:
        from app.storage.database import ContentPublishRecord
        from sqlalchemy import select
        for draft_id in target_ids:
            p_result = await s.execute(select(ContentPublishRecord).where(ContentPublishRecord.draft_id == draft_id))
            for row in p_result.scalars().all():
                await s.delete(row)
        await s.commit()
        print("Cleared old publish records")
    
    for draft_id in target_ids:
        print(f'Queuing {draft_id}...')
        try:
            publish_id = await runtime.square_publisher.queue(draft_id)
            print(f'  Queued as {publish_id}')
            print(f'Publishing {publish_id}...')
            result = await runtime.square_publisher.publish(publish_id)
            print(f'Result: {result}')
        except Exception as e:
            print(f'Error: {type(e).__name__}: {e}')

asyncio.run(main())