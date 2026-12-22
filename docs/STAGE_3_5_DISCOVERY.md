# Stage 3.5 — Editorial Intelligence discovery

## مصدر الحقيقة والنطاق

يعتمد هذا الاكتشاف على `docs/CURRENT_SYSTEM_AUDIT.md` والكود وقاعدة البيانات الحالية. المرحلة 3.5 تعدل Writer وEvidence Bridge وعرض المسودة فقط. لا تعيد بناء WebSocket أو Order Book أو محركات 1–2.4 أو Event Detection أو Review/Approval أو قواعد Publisher.

## المسار الحالي من Event إلى Draft

`ContentEventService.scan()` يبني snapshot ثم `EventDetector.candidates()` و`EvidenceBuilder.build()` ويحفظ event/evidence. يقرأ `ContentWriterService.scan()` الأحداث المقبولة، ثم `generate()` يجلب evidence/score/conflicts، ويبني `WritingContext` عبر `ContextBuilder`. يحول `FactRegistry` الأدلة الطازجة إلى facts، لكن `top_facts=facts[:3]`. يختار `StyleSelector` غالبًا ENGAGING، ثم يطبع `DeterministicTemplateProvider` أسماء `event_type` و`fact_type` داخل قالب ثابت.

## الأدلة التي تصل حاليًا

Evidence الحالية تحفظ: price، delta، volume، open_interest، funding، liquidations، wall_strength، basis، lead_lag. تصل freshness/readiness/relation/reliability/contribution/source group ووقت المصدر والمرجع. بسبب ترتيب الأدلة و`facts[:3]` تصل غالبًا price ثم open_interest ثم funding إلى النص.

## الأدلة التي تضيع قبل الكاتب

Trade rate، CVD value، buy/sell volume، OI change، liquidation count/notional المفصل، spot/futures confirmation، order-book/depth imbalance، bid/ask ratio، wall distance، vacuum score، large-trade details، spread وslippage موجودة جزئيًا upstream لكنها غير محفوظة في Evidence 3.1 الحالية. Score breakdown يُجلب في Writer ولا يدخل Context أو النص. لن يعيد Writer حساب أي منها؛ سيستخدم فقط ما يصل في evidence/event payload، ويوثق الباقي كغير متاح.

## السبب الجذري للتكرار والأسماء التقنية

- `DeterministicTemplateProvider.generate()` يملك بنية واحدة تقريبًا لكل styles.
- `StyleSelector` يعيد ENGAGING كخيار عام ولا يمرر history فعليًا.
- `ContextBuilder` يختار أول ثلاث facts بدل اختيار تحريري حسب الحدث.
- `event_type.replace("_", " ")` يطبع الاسم الداخلي الإنجليزي.
- `f"• {fact_type}: {display_value}"` يطبع أسماء الحقول البرمجية.
- `content_phrase_history` يُكتب لكنه لا يُقرأ لمنع التشابه.

## الملفات المخطط تعديلها

- `app/content_engine/writer/{service,engine,models,repository,config}.py`
- `app/content_engine/service.py` إضافة facts من مصادر موجودة فقط، دون تغيير detector/scorer.
- `app/telegram_review/service.py` لجعل hash/fact/compliance على final text.
- `app/square_publisher/service.py` لاستخدام final text حرفيًا دون إعادة صياغة.
- `app/api/routes.py`, `dashboard/app.py`, `app/config.py`, `README.md`.

## الملفات الجديدة

- `app/content_engine/writer/editorial.py`
- اختبارات المرحلة 3.5.
- وثائق architecture/evidence/style/implementation/live/quality المطلوبة.

## ما لن يتغير

WebSocket، normalization، order books، محركات السوق 1–2.4، EventDetector وEventScorer وFact Registry provenance، Review/Approval semantics، authorization، publisher idempotency/auth/rate rules، وجداول السوق الخام. لن يحدث حذف/VACUUM/dbstat runtime، ولن يُنشأ Auto Publisher worker.
