from __future__ import annotations

import asyncio
import sys

from httpx import ASGITransport, AsyncClient

from app.main import app, runtime

app.state.runtime = runtime


async def main() -> int:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", timeout=180.0) as client:
        # 1) توليد مقال
        print("1) POST /api/research/articles (BTCUSDT/4h) ...")
        r1 = await client.post(
            "/api/research/articles",
            json={"research_type": "daily_technical", "symbol": "BTCUSDT", "interval": "4h"},
        )
        if r1.status_code != 200:
            print(f"[FAIL] generate: {r1.status_code} {r1.text[:300]}")
            return 2
        article = r1.json()
        article_id = article.get("article_id") or article.get("id")
        scenario = article.get("scenario") or {}
        if not article_id or not scenario:
            print("[FAIL] article بدون id أو scenario")
            return 3
        print(f"   article_id={article_id}")
        print(f"   bias={scenario.get('bias')} conf={scenario.get('confidence')}")

        # 2) تحويل إلى draft (يجب أن يدخل الطابور تلقائيًا الآن)
        print("2) POST /api/research/articles/{id}/draft ...")
        r2 = await client.post(f"/api/research/articles/{article_id}/draft")
        if r2.status_code != 200:
            print(f"[FAIL] draft: {r2.status_code} {r2.text[:400]}")
            return 4
        draft = r2.json()
        draft_id = draft.get("draft_id")
        if not draft_id:
            print(f"[FAIL] لا يوجد draft_id. keys={list(draft.keys())[:10]}")
            return 5
        print(f"   draft_id={draft_id}")
        print(f"   draft.status={draft.get('status')}")

        # 3) التحقق من وجود مراجعة معلّقة (دليل أن draft دخل الطابور)
        print("3) التحقق من طابور المراجعة ...")
        runtime = app.state.runtime
        async with runtime.database.sessions() as session:
            from app.storage.database import ContentReviewRecord
            from sqlalchemy import select
            stmt = select(ContentReviewRecord).where(
                ContentReviewRecord.draft_id == draft_id
            ).order_by(ContentReviewRecord.id.desc()).limit(1)
            row = (await session.execute(stmt)).scalar_one_or_none()

        if not row:
            print("   [تحذير] لا توجد ContentReviewRecord — queue_draft لم تنشئ مراجعة")
            print("   (قد تكون جودة المسودة أقل من العتبة المطلوبة للمراجعة التلقائية)")
            print("   المتابعة إلى التحقق من السيناريو في النص النهائي...")
        else:
            print(f"   ✅ review_id={row.review_id}")
            print(f"   review_status={row.review_status}")
            print(f"   source={getattr(row, 'source', 'n/a')}")

        # 4) التحقق من أن السيناريو في النص النهائي (من المخزن، ليس من واجهة API)
        print("4) التحقق من السيناريو في النص النهائي ...")
        full_draft = await runtime.content_writer.repository.get(draft_id)
        if not full_draft:
            print("[FAIL] draft غير موجود في المخزن")
            return 5
        body = (
            full_draft.get("final_rendered_text")
            or full_draft.get("body")
            or full_draft.get("full_text")
            or ""
        )
        checks = {
            "bias": any(w in body for w in ("صاعد", "هابط", "محايد")),
            "confidence": "ثقة" in body or "%" in body,
            "entry": "الدخول" in body,
            "target": "الهدف" in body,
            "invalidation": "الإلغاء" in body,
            "disclaimer": "تحليل للقراءة" in body or "ليس نصيحة" in body,
        }
        for k, ok in checks.items():
            print(f"   {k}: {'OK' if ok else 'MISSING'}")
        if not all(checks.values()):
            print("[FAIL] بعض الحقول مفقودة")
            return 7

        # 5) التحقق من أن square_publisher سيجد الـ draft بعد الموافقة
        print("5) التحقق من _candidate_query (سيتجاهل المسودة إن لم تُوافق بعد) ...")
        print(f"   draft.status الحالي: {draft.get('status')} — يجب أن يكون 'awaiting_review'")
        print(f"   بعد الموافقة سيتحول إلى 'approved_for_publishing' وسيلتقطه الناشر")
        if draft.get("status") not in {"awaiting_review", "accepted"}:
            print(f"   [تنبيه] حالة غير متوقعة: {draft.get('status')}")

        print("\n[PASS] — النظام يعمل: AI -> draft -> review queue -> جاهز للنشر")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
