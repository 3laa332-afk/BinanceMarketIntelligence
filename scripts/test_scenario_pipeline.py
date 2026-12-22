from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from app.config import Settings
from app.runtime import MarketRuntime


def _pp(title: str, value) -> None:
    print(f"\n===== {title} =====")
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


async def main() -> int:
    print("1) تهيئة Settings + MarketRuntime ...")
    settings = Settings()
    runtime = MarketRuntime(settings)

    print("2) تهيئة قاعدة البيانات ...")
    await runtime.database.initialize()

    print("3) تحميل الأخبار المخزنة ...")
    try:
        await runtime.news_intelligence.initialize(database=runtime.database)
    except Exception as e:
        print(f"   [تحذير] فشل initialize: {type(e).__name__}: {e}")

    print("4) تحديث RSS (قد يأخذ 2-5 ثوان) ...")
    try:
        await runtime.news_intelligence.refresh()
    except Exception as e:
        print(f"   [تحذير] فشل refresh: {type(e).__name__}: {e}")

    news_count = len(getattr(runtime.news_intelligence, "items", []) or [])
    print(f"   عدد الأخبار المتاحة: {news_count}")

    print("5) توليد التحليل + السيناريو لـ BTCUSDT/4h ...")
    try:
        article = await runtime.research_writer.generate(
            "daily_technical",
            symbol="BTCUSDT",
            interval="4h",
        )
    except Exception as e:
        print(f"   [فشل] generate: {type(e).__name__}: {e}")
        return 2

    scenario = article.get("scenario")
    if not scenario:
        print("   [تحذير] لا يوجد scenario في article")
        return 3

    _pp("SCENARIO", scenario)

    if scenario.get("error"):
        print(f"\n[FAIL] السيناريو يحتوي على error: {scenario['error']}")
        return 4

    if not scenario.get("scenarios"):
        print("\n[FAIL] لا توجد سيناريوهات (scenarios=[])")
        return 5

    required = {"name", "trigger", "entry", "invalidation", "target", "risk_reward", "probability"}
    for i, s in enumerate(scenario["scenarios"], start=1):
        missing = required - set(s.keys())
        if missing:
            print(f"\n[FAIL] السيناريو #{i} ينقصه: {missing}")
            return 6

    out_dir = Path("scripts/out")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "scenario_sample.json"
    payload = {
        "symbol": "BTCUSDT",
        "interval": "4h",
        "news_count": news_count,
        "article_meta": {
            "title": article.get("title"),
            "research_type": article.get("research_type"),
        },
        "scenario": scenario,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n[OK] تم حفظ الناتج في: {out_path}")
    print("[PASS]")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
