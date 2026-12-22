from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from app.config import get_settings
from app.runtime import MarketRuntime


async def main() -> None:
    settings = get_settings()
    runtime = MarketRuntime(settings)
    await runtime.database.initialize()

    print("=" * 60)
    print("أداء النظام - قياس الزمن والحجم")
    print("=" * 60)

    results = {}

    # 1. قياس زمن جلب الأخبار
    print("\n[1] قياس زمن جلب الأخبار (news_intelligence.refresh)...")
    t0 = time.perf_counter()
    try:
        await runtime.news_intelligence.refresh()
        news_time = time.perf_counter() - t0
        news_count = len(getattr(runtime.news_intelligence, "items", []) or [])
        print(f"   الوقت: {news_time:.2f} ثانية")
        print(f"   عدد الأخبار: {news_count}")
        results["news_fetch_seconds"] = news_time
    except Exception as e:
        print(f"   خطأ: {type(e).__name__}: {e}")
        results["news_fetch_seconds"] = None
        results["news_error"] = str(e)

    # 2. قياس زمن توليد المقال + السيناريو
    print("\n[2] قياس زمن توليد المقال + السيناريو (research_writer.generate)...")
    t0 = time.perf_counter()
    try:
        article = await runtime.research_writer.generate(
            "daily_technical", symbol="BTCUSDT", interval="4h"
        )
        article_time = time.perf_counter() - t0
        scenario = article.get("scenario") or {}
        print(f"   الوقت: {article_time:.2f} ثانية")
        print(f"   السيناريو موجود: {bool(scenario)}")
        print(f"   الميل: {scenario.get('bias', 'غير متوفر')}")
        print(f"   الثقة: {scenario.get('confidence', 'غير متوفر')}")
        results["article_generation_seconds"] = article_time
        results["scenario_present"] = bool(scenario)
        results["scenario_bias"] = scenario.get("bias")
        results["scenario_confidence"] = scenario.get("confidence")
    except Exception as e:
        print(f"   خطأ: {type(e).__name__}: {e}")
        results["article_generation_seconds"] = None
        results["article_error"] = str(e)

    # 3. قياس زمن تحويل المقال إلى Draft
    print("\n[3] قياس زمن تحويل المقال إلى Draft (create_review_draft)...")
    t0 = time.perf_counter()
    try:
        report, _ = await runtime.chart_intelligence.generate("BTCUSDT", "spot", "4h")
        draft = await runtime.chart_intelligence.create_review_draft(
            runtime, report, research_article_id=article.get("article_id")
        )
        draft_time = time.perf_counter() - t0
        draft_id = draft.get("draft_id") if isinstance(draft, dict) else draft.draft_id
        print(f"   الوقت: {draft_time:.2f} ثانية")
        print(f"   معرف المسودة: {draft_id}")
        results["draft_creation_seconds"] = draft_time
        results["draft_id"] = draft_id
    except Exception as e:
        print(f"   خطأ: {type(e).__name__}: {e}")
        results["draft_creation_seconds"] = None
        results["draft_error"] = str(e)

    # 4. قياس زمن استخراج النص النهائي
    print("\n[4] قياس زمن استخراج النص النهائي (render_final_post)...")
    t0 = time.perf_counter()
    try:
        from app.square_publisher.renderer import render_final_post
        full_draft = await runtime.content_writer.repository.get(draft_id)
        facts = await runtime.content_writer.repository.facts(draft_id)
        final_post = render_final_post(full_draft, facts)
        render_time = time.perf_counter() - t0
        print(f"   الوقت: {render_time:.2f} ثانية")
        print(f"   حجم النص: {len(final_post)} حرف")
        results["render_final_seconds"] = render_time
        results["final_post_length"] = len(final_post)
    except Exception as e:
        print(f"   خطأ: {type(e).__name__}: {e}")
        results["render_final_seconds"] = None
        results["render_error"] = str(e)

    # summary
    print("\n" + "=" * 60)
    print("ملخص الأداء")
    print("=" * 60)
    total_time = sum(
        v for v in [results.get("news_fetch_seconds", 0) or 0,
                    results.get("article_generation_seconds", 0) or 0,
                    results.get("draft_creation_seconds", 0) or 0,
                    results.get("render_final_seconds", 0) or 0]
    )
    print(f"   الوقت الإجمالي: {total_time:.2f} ثانية")
    print(f"   أقل من 30 ثانية: {'نعم' if total_time < 30 else 'لا'}")
    payload_size_kb = len(json.dumps(results, ensure_ascii=False)) / 1024
    print(f"   حجم البيانات: {payload_size_kb:.2f} كيلوبايت")
    print(f"   أقل من 50 كيلوبايت: {'نعم' if payload_size_kb < 50 else 'لا'}")

    # Save results
    out_path = Path("scripts/out") / "performance_audit.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n   تم حفظ النتائج في: {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
