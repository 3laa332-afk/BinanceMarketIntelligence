from __future__ import annotations

import asyncio
import json
import sys

from httpx import ASGITransport, AsyncClient

from app.main import app, runtime

app.state.runtime = runtime


async def main() -> int:
    await runtime.database.initialize()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1) أولاً نولّد مقالاً جديدًا (يحتوي scenario)
        print("1) توليد مقال جديد ...")
        r = await client.post(
            "/api/research/articles",
            json={"research_type": "daily_technical", "symbol": "BTCUSDT", "interval": "4h"},
            timeout=120.0,
        )
        print(f"   status={r.status_code}")
        if r.status_code != 200:
            print(f"   [FAIL] {r.text[:500]}")
            return 2
        article = r.json()
        if "scenario" not in article:
            print("   [FAIL] article بدون scenario")
            return 3
        print(f"   scenario.bias={article['scenario'].get('bias')}, "
              f"confidence={article['scenario'].get('confidence')}")

        # 2) استعلام /api/scenarios
        print("\n2) استعلام /api/scenarios?symbol=BTCUSDT&min_confidence=0.0 ...")
        r2 = await client.get("/api/scenarios", params={"symbol": "BTCUSDT", "limit": 5})
        print(f"   status={r2.status_code}")
        data = r2.json()
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str)[:2000])

        if r2.status_code != 200:
            print("[FAIL] endpoint أعاد خطأ")
            return 4
        if data.get("count", 0) < 1:
            print("[FAIL] لم يُعد أي سيناريو")
            return 5
        print("\n[PASS]")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
