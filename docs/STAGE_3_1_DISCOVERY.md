# اكتشاف المرحلة 3.1

## ما وجدته

- نقطة التشغيل هي `app.main:app`، ودورة الحياة تشغّل نسخة واحدة من `MarketRuntime`.
- الحالة الحية الموحّدة موجودة في `MarketRuntime.latest`، وتضم السعر والتدفق وDelta وCVD والمشتقات والسيولة. وتوجد حالات المقارنة في `SpotFuturesEngine.states`، والجدران والفجوات في `LiquidityEngine`.
- التخزين الحالي SQLAlchemy async فوق SQLite/WAL، مع قفل كتابة وتجميع خارج مسار WebSocket.
- المرحلة 2.3 محفوظة في `phase23_records`، والمرحلة 2.4 في `spot_futures_pairs` و`basis_snapshots` و`lead_lag_snapshots` و`cross_market_states`.
- صحة WebSocket والطوابير والـOrder Book متاحة من كائنات runtime الحالية؛ لن يُفتح مصدر بيانات أو polling جديد.

## التعديلات المخططة

- تعديل `app/config.py`, `app/runtime.py`, `app/storage/database.py`, `app/api/routes.py`, `dashboard/app.py`, `README.md`.
- إضافة حزمة `app/content_engine`، واختبارات `tests/test_content_engine.py`.
- إضافة جداول `content_events`, `content_event_evidence`, `content_event_score_breakdown`, `content_event_conflicts` وفهارسها بإنشاء غير هدّام.
- إضافة وثائق التنفيذ والأنواع والتسجيل والاختبار الحي.

## مصادر البيانات

لقطات `runtime.latest`، مخرجات `trade_flow`, `derivatives`, `liquidations`, `liquidity`, `orderbooks`، وحالات `spot_futures` الحالية فقط. وقت المصدر هو `event_time` أو الوقت المسجل داخل المخرج، وليس وقت العرض.

## المخاطر والتخفيف

- اختلاف اكتمال الحقول بين الأسواق: كل قيمة مفقودة تسجل unavailable بصفر ولا تُخمّن.
- تضخيم الثقة من مشتقات المصدر نفسه: تستخدم `source_group` ويُحسب الاستقلال على المجموعات الفريدة.
- الضغط على مسار الجمع وSQLite: الفحص دوري مستقل، غير متداخل، والكتابة دفعة واحدة خلف قفل التخزين الحالي.
- ضوضاء الأحداث: baseline قوي، بوابات اكتمال وحداثة، تعارض، وتكرار قبل القبول.

## خطة التنفيذ

نماذج وإعدادات، بناء أدلة وبوابات، كشف وتسجيل شفاف، مستودع وجداول، خدمة دورية، API قراءة فقط، تبويب مراقبة عربي، ثم اختبارات ووثائق.

## ما لن يتغير

لن تتغير البيانات الخام أو WebSocket أو sequence للـOrder Book أو الطوابير أو micro-batching/coalescing أو مطابقة Spot/Futures أو حسابات 2.3/2.4 أو START/STOP. لا تداول، ولا مفاتيح خاصة، ولا LLM، ولا كتابة منشورات أو نشر.
