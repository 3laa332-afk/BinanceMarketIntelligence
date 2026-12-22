#!/usr/bin/env python3
import asyncio
from app.config import Settings
from app.runtime import MarketRuntime

async def check():
    settings = Settings()
    runtime = MarketRuntime(settings)
    if hasattr(runtime, 'research_writer') and runtime.research_writer:
        for symbol in ['BTCUSDT', 'ETHUSDT']:
            try:
                article = await runtime.research_writer.generate('daily_technical', symbol=symbol, interval='4h')
                scenario = article.get('scenario') or {}
                confidence = float(scenario.get('confidence', 0))
                print(f'{symbol}: article_id={article.get("article_id")}, confidence={confidence}')
            except Exception as e:
                print(f'{symbol}: ERROR - {e}')
    else:
        print('research_writer not available')

asyncio.run(check())