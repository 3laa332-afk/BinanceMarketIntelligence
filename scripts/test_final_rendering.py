from __future__ import annotations

import asyncio
import sys

from httpx import ASGITransport, AsyncClient

from app.main import app, runtime
from app.square_publisher.renderer import render_final_post

app.state.runtime = runtime


async def main() -> int:
    await runtime.database.initialize()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1) ولّد مقالاً جديداً
        print("1) توليد مقال ...")
        r1 = await client.post(
            "/api/research/articles",
            json={"research_type": "daily_technical", "symbol": "BTCUSDT", "interval": "4h"},
            timeout=120.0,
        )
        if r1.status_code != 200:
            print(f"[FAIL] generate: {r1.status_code} {r1.text[:300]}")
            return 2
        article = r1.json()
        article_id = article.get("article_id") or article.get("id")
        scenario = article.get("scenario") or {}
        if not article_id or not scenario:
            print(f"[FAIL] article بدون id أو scenario. keys: {list(article.keys())[:10]}")
            return 3
        print(f"   article_id={article_id} | bias={scenario.get('bias')} | conf={scenario.get('confidence')}")

        # 2) حوّل المقال إلى draft
        print("2) تحويل إلى draft ...")
        r2 = await client.post(
            f"/api/research/articles/{article_id}/draft", timeout=120.0
        )
        if r2.status_code != 200:
            print(f"[FAIL] draft: {r2.status_code} {r2.text[:400]}")
            return 4
        draft_ref = r2.json()
        draft_id = draft_ref.get("draft_id")
        print(f"   draft_id={draft_id}")

        # 3) جلب draft الكامل والحقائق من المخزن
        full_draft = await runtime.content_writer.repository.get(draft_id)
        if not full_draft:
            print("[FAIL] draft غير موجود في المخزن")
            return 5
        facts = await runtime.content_writer.repository.facts(draft_id)

        # 4) استدعاء render_final_post مباشرة
        print("3) استدعاء render_final_post ...")
        final_post = render_final_post(full_draft, facts)
        print("\n--- FINAL POST (أول 2000 حرف) ---")
        safe_post = final_post.encode("cp1256", errors="replace").decode("cp1256")
        print(safe_post[:2000])
        print("--- END ---\n")

        # 5) تحقق من بقاء الكلمات المفتاحية بعد الحراسات
        checks = {
            "bias_arabic": any(w in final_post for w in ("صاعد", "هابط", "محايد")),
            "scenario_header": "السيناريو" in final_post or "التحليل الذكي" in final_post,
            "has_entry": "الدخول" in final_post,
            "has_target": "الهدف" in final_post,
            "has_invalidation": "الإلغاء" in final_post,
            "has_disclaimer": "تحليل للقراءة" in final_post or "ليس نصيحة" in final_post,
        }
        for k, ok in checks.items():
            print(f"   {k}: {'OK' if ok else 'MISSING'}")

        if not all(checks.values()):
            print("\n[FAIL] بعض الحقول فقدت بعد render_final_post")
            return 6

        print("\n[PASS] — السيناريو محفوظ بعد فحوصات الحراسات!")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
