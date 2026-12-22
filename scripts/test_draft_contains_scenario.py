from __future__ import annotations

import asyncio
import sys

from httpx import ASGITransport, AsyncClient

from app.main import app, runtime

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

        # جلب النص الكامل من المخزن
        full_draft = await runtime.content_writer.repository.get(draft_id)
        if not full_draft:
            print("[FAIL] draft غير موجود في المخزن")
            return 5

        # 3) اختبر محتوى النص النهائي
        print("3) التحقق من النص النهائي ...")
        body = (
            full_draft.get("final_rendered_text")
            or full_draft.get("body")
            or full_draft.get("full_text")
            or ""
        )
        if not body:
            print(f"[FAIL] لا يوجد نص في draft. keys: {list(full_draft.keys())}")
            return 5

        checks = {
            "bias_arabic": any(w in body for w in ("صاعد", "هابط", "محايد")),
            "confidence": "ثقة" in body or "%" in body,
            "scenario_header": "السيناريو" in body or "التحليل الذكي" in body,
            "has_entry": "الدخول" in body,
            "has_target": "الهدف" in body,
            "has_invalidation": "الإلغاء" in body,
            "has_disclaimer": "تحليل للقراءة" in body or "ليس نصيحة" in body,
        }
        for k, ok in checks.items():
            print(f"   {k}: {'OK' if ok else 'MISSING'}")

        if not all(checks.values()):
            print("\n[FAIL] بعض الحقول مفقودة")
            print("\n--- BODY (أول 2000 حرف) ---")
            print(body[:2000])
            return 6

        print("\n[PASS] — السيناريو يظهر في المنشور النهائي!")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
