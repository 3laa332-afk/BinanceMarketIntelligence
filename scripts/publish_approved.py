#!/usr/bin/env python3
import asyncio
from app.config import Settings
from app.runtime import MarketRuntime

async def main():
    settings = Settings()
    runtime = MarketRuntime(settings)
    await runtime.database.initialize()
    
    # البحث عن المسودات المعتمدة
    async with runtime.database.sessions() as session:
        from app.storage.database import ContentDraftRecord
        from sqlalchemy import select
        stmt = select(ContentDraftRecord).where(ContentDraftRecord.status == "approved_for_publishing")
        rows = (await session.execute(stmt)).scalars().all()
        print(f"Found {len(rows)} approved drafts")
        for row in rows:
            try:
                print(f"Draft ID: {row.draft_id}, Symbol: {row.symbol}")
            except UnicodeEncodeError:
                print(f"Draft ID: {row.draft_id}, Symbol: {row.symbol} (encoding issue)")
    
    # محاولة النشر - only publish the 2 new ones
    target_ids = [
        "draft-a01921ef47984aa88e5b01681b7aeb0b",
        "draft-6290210863004324a524e78c7c2740f4"
    ]
    for draft_id in target_ids:
        print(f"Publishing {draft_id}...")
        try:
            result = await runtime.square_publisher.publish(draft_id)
            print(f"Result: {result}")
        except Exception as e:
            print(f"Error: {type(e).__name__}: {e}")

if __name__ == "__main__":
    asyncio.run(main())