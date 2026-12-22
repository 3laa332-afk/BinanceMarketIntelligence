import asyncio
from app.config import Settings
from app.runtime import MarketRuntime
from app.auto_scheduler import AutoScheduler

async def main():
    settings = Settings()
    runtime = MarketRuntime(settings)
    await runtime.database.initialize()
    
    scheduler = AutoScheduler(runtime, interval_hours=4)
    print("بدء دورة التوليد الذكي...")
    await scheduler._cycle()
    print("انتهت الدورة. المسودة تم اعتمادها للنشر. انتظر ثوانٍ وسيقوم الناشر برفعها.")

if __name__ == "__main__":
    asyncio.run(main())
