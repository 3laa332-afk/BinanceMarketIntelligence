# التدقيق الفني للحالة الحالية — BinanceMarketIntelligence

**وقت التدقيق:** 2026-08-05، المنطقة الزمنية Asia/Riyadh.  
**الحالة:** هذا تقرير تاريخي ولا يعكس تشغيل 2026-11-08؛ تحقّق من الواجهات والإعدادات الحية قبل الاعتماد على استنتاجاته عن النشر.  
**نوع التدقيق:** قراءة فقط للكود، SQLite، واجهات الصحة، العمليات والسجلات الحالية. لم تُشغّل migrations أو اختبارات تكتب بيانات، ولم تتغير حالة أي مسودة، ولم يحدث نشر.  
**مصدر الحقيقة:** الكود وقاعدة البيانات والتشغيل الحالي. بعض ملفات README/الخطة أقدم من التنفيذ، ولذلك لا تُستخدم وحدها لإثبات الحالة الراهنة.

## خلاصة تنفيذية

النظام الأساسي لجمع السوق وتحليله يعمل فعليًا: WebSocket حي، 40/40 دفتر أوامر متزامن، صفر drops/reconnects/storage errors في لقطة التدقيق، ومحركات السيولة والمشتقات وSpot/Futures تعمل. مراحل المحتوى 3.1–3.3 موجودة وتعمل، لكن الكاتب الحالي **مولّد قوالب deterministic** وليس Editorial Engine؛ آخر 20 مسودة متشابهة بمتوسط 82.84% و18/20 منها بأسلوب ENGAGING. مرحلة 3.4 نجحت يدويًا في نشر منشورين، لكنها ليست نشرًا تلقائيًا: لا يوجد Publisher worker أو scanner، وهي معطلة حاليًا. يوجد خطر تشغيلي مرتفع من SQLite بحجم 113.3GB وتراكم `liquidity_records` إلى نحو 70.5 مليون رقم تسلسلي. كما أن 76/76 إشعار مراجعة مسجلًا فشل، رغم أن Telegram polling متصل حاليًا.

## 1. الحالة الحالية للمراحل

### المرحلة 1 — الجمع والتطبيع والتخزين والقراءة

- **مكتملة فعليًا:** نعم للنطاق المعلن.
- **تعمل الآن:** نعم؛ REST سليم، WebSocket حي، 123,078 رسالة منذ آخر تشغيل، صفر drops/reconnects/errors.
- **الاستقرار:** جيد لحظيًا وتدعمه اختبارات حية سابقة؛ لا يمكن إثبات نمو الذاكرة طويلًا من لقطة واحدة.
- **المنفذ:** Spot وUSD-M streams، REST، normalization، queues، micro-batching، SQLite، FastAPI، Streamlit، universe ديناميكي وتنبيهات اختيارية.
- **غير المنفذ:** لا تداول ولا أوامر حساب؛ وهذا مقصود. Multi-level depth للكون الكامل غير منفذ.
- **مشكلات مفتوحة:** قاعدة البيانات ضخمة جدًا؛ بعض aggTrade oldest-age المعروض يتجاوز 1500 ثانية رغم coalescing، ويحتاج تفسيرًا قبل اعتباره latency فعليًا.
- **ملفات رئيسية:** `app/collectors/*`, `app/normalization/binance.py`, `app/runtime.py`, `app/storage/database.py`, `app/universe/*`, `app/api/routes.py`, `dashboard/app.py`.

### المرحلة 2.1 — دفتر الأوامر المحلي

- **مكتملة/تعمل:** نعم؛ 40 requested، 40 synchronized، صفر stale/true gaps حاليًا.
- **الاستقرار:** جيد في التشغيل الحالي والبوابات الحية التاريخية.
- **المنفذ:** snapshot + diff alignment، فصل Spot/Futures، generation/resync، sharded depth queues.
- **غير المنفذ:** Advanced tier محدود وليس كل الكون.
- **مشكلات:** لا مشكلة وظيفية حالية مثبتة؛ counters التاريخية تعرض 96 resync requests و40 completed، وكلها استقرت.
- **ملفات:** `app/orderbooks/book.py`, `app/orderbooks/manager.py`, `app/collectors/websocket_manager.py`, `app/runtime.py`.

### المرحلة 2.2 — السيولة والجدران والفراغ

- **مكتملة/تعمل:** نعم؛ engine healthy، 5,827 received/processed، صفر drops/errors، 532 active walls، 49 vacuums.
- **الاستقرار:** المسار الحي مستقر؛ التخزين التاريخي غير مستدام بالحجم الحالي.
- **المنفذ:** wall lifecycle، vacuum، slippage، freshness، confidence، queue مستقلة وتخزين.
- **غير المنفذ:** لا توجد مشكلة نطاق معلنة، لكن سياسة الاحتفاظ لا تمنع التراكم الحالي بكفاءة كافية.
- **مشكلة مفتوحة:** `liquidity_records` بلغ `max(id)=70,536,813` وهو المساهم المرجح الأكبر في ملف 113.3GB.
- **ملفات:** `app/engines/liquidity_engine.py`, `app/orderbooks/book.py`, `app/runtime.py`, `dashboard/liquidity_presentation.py`.

### المرحلة 2.3 — الصفقات الكبيرة والتصفيات والمشتقات

- **مكتملة/تعمل:** نعم؛ large trade وliquidations وOI/Funding healthy، queues صفر تقريبًا.
- **الاستقرار:** جيد حاليًا؛ forceOrder محدود بطبيعته كمصدر عام.
- **المنفذ:** robust baselines، clusters، possible absorption، liquidation aggregation، OI/Funding histories وحالة مشتقات وصفية.
- **غير المنفذ:** لا تُخزن كل صفقة خام ولا يدّعي المصدر اكتمال التصفيات.
- **مشكلات:** لا خطأ حالي مثبت؛ `phase23_records max(id)=493,839` تراكم معتبر لكنه أصغر بكثير من السيولة.
- **ملفات:** `app/engines/large_trade_engine.py`, `liquidation_engine.py`, `derivatives_engine.py`, `derivatives_state_engine.py`, `runtime.py`.

### المرحلة 2.4 — Spot/Futures وBasis وLead/Lag

- **مكتملة وظيفيًا:** نعم؛ **جاهزية البيانات جزئية**.
- **تعمل الآن:** نعم؛ 355 basis pairs ready، لكن Lead/Lag ready لزوجين فقط، 38 warming، 7 inconclusive.
- **الاستقرار:** queue صفر، processed=received=143,904، drops=0؛ جيد تشغيليًا.
- **المنفذ:** pair matching، basis robust z-score، lead/lag على شبكة ثانية، hysteresis وفحوص coverage/stability.
- **غير المنفذ:** لا دقة حقيقية 250/500ms ولا إثبات سببية.
- **مشكلات:** محدودية جاهزية Lead/Lag؛ 68,142 stale rejected و87,138 insufficient samples حاليًا.
- **ملفات:** `app/engines/spot_futures_engine.py`, `app/runtime.py`, `dashboard/cross_market_presentation.py`.

### المرحلة 3.1 — اكتشاف أحداث المحتوى وتجميع الأدلة

- **مكتملة وظيفيًا:** نعم، لكن الأداء والتغطية يحتاجان تحسينًا.
- **تعمل الآن:** نعم؛ 129 scans، 8,855 candidates، 161 accepted في عمر العملية، 3 active الآن، `last_error=null`.
- **الاستقرار:** لا تسقط Backend عند الخطأ، لكن آخر scan استغرق 11,419ms وهو أطول من interval الافتراضي 10s.
- **المنفذ:** EventDetector، EvidenceBuilder، Freshness/Conflict/Score/Duplicate gates، تخزين أربعة جداول وAPI.
- **غير المنفذ:** Evidence لا يشمل كل مخرجات مراحل 1–2؛ `_facts()` يحصر الأدلة في تسعة أنواع.
- **مشكلات:** 6,457 رفض incomplete و7,585 duplicate خلال العملية؛ جدول الأحداث يحتوي 39,221 سجلًا، منها 16,718 insufficient و11,433 rejected.
- **ملفات:** `app/content_engine/service.py`, `event_detector.py`, `evidence_builder.py`, `event_scorer.py`, `repository.py`, `models.py`.

> ملاحظة تسمية: المشروع يحتوي أيضًا على `intelligence_reports` بإصدار حساب 3.1.5 من مسار تقارير تعليمي أقدم. هذا ليس هو Content Event Engine المسمى 3.1 في سلسلة النشر الحالية.

### المرحلة 3.2 — الكاتب

- **مكتملة كتطبيق قوالب:** نعم. **غير مكتملة ككاتب تحريري احترافي متنوع.**
- **تعمل الآن:** نعم؛ provider=`deterministic`، 143 scans، 148 drafts في عمر العملية، `last_error=null`.
- **الاستقرار:** جيد؛ آخر scan 538ms، آخر generation 690ms، ولا توجد failures في metrics الحالية.
- **المنفذ:** ContextBuilder، FactRegistry، StyleSelector، 7 style enums، deterministic templates، Fact/Compliance/Humor/Consistency gates، quality scoring والتخزين.
- **غير المنفذ:** لا LLM فعلي؛ إعداد `llm` لا يملك provider implementation. لا Variation Engine مستقل، ولا بناء قصة متعددة الفقرات من الأدلة.
- **مشكلات:** تشابه مرتفع، أسماء أحداث/حقول تقنية في المسودات الخام، واستخدام أول 3 facts فقط.
- **ملفات:** `app/content_engine/writer/service.py`, `engine.py`, `models.py`, `repository.py`, `config.py`.

### المرحلة 3.3 — المراجعة والاعتماد

- **مكتملة وظيفيًا:** نعم لمساري Telegram وStreamlit، مع مشكلات تشغيلية.
- **تعمل الآن:** polling instance واحدة، Telegram connected، authorization configured؛ Queue الحالية صفر.
- **الاستقرار:** lifecycle واحد ولا polling conflict. لكن جميع سجلات الإشعار 76 حالتها failed.
- **المنفذ:** Review Queue، freshness/quality thresholds، Telegram callbacks، Streamlit editor، identity/source authorization، Approval Gate، transactions، expiry/invalidation.
- **غير المنفذ:** لا تفسير محفوظ لسبب فشل notification beyond status؛ وثيقة live test القديمة لا تثبت credentialed E2E، وإن كان التشغيل الحالي يثبت اتصال poller واعتمادات فعلية.
- **مشكلات:** 71 review expired مقابل 6 approved، 4 unauthorized Streamlit failures تاريخية، فشل كل notifications المحفوظة.
- **ملفات:** `app/telegram_review/service.py`, `repository.py`, `authorization.py`, `bot.py`, `models.py`, `app/api/routes.py`, `dashboard/app.py`.

### المرحلة 3.4 — Binance Square Publisher

- **مكتملة جزئيًا:** نشر نصي يدوي مثبت؛ ليست منظومة auto-publish مكتملة.
- **تعمل الآن:** الخدمة موجودة ومهيأة بالمفتاح لكن `enabled=false`؛ لا Publisher task في `MarketRuntime`.
- **الاستقرار:** نجح منشوران، أُلغي سجلان، ومنع التكرار موجود. لا توجد بوابة استقرار 20 دقيقة موثقة للنسخة النهائية.
- **المنفذ:** queue/execute API يدويان، شرط `approved_for_publishing`، per-publish lock، unique draft id، freshness، transactions، rate cap process-local، network retries، auth no-retry، attempt log، Final Renderer، UTF-8 file boundary وBinance official library.
- **غير المنفذ:** auto worker، image publishing في الخدمة، response HTTP code/link persistence، persistent rate window، scheduler فعلي لـ`retry_scheduled`، سجل النص النهائي المرسل.
- **مشكلات:** Publisher يعيد صياغة النص قبل الإرسال ولا يحفظ النص النهائي؛ لذلك لا يمكن إثبات مطابقته لاحقًا من DB. `decode(..., "replace")` ما زال مستخدمًا لتحليل مخرجات subprocess. السجل الملغي `final_rendering_failed` احتسب محاولتين قديمتين رغم عدم وصوله للشبكة.
- **ملفات:** `app/square_publisher/service.py`, `renderer.py`, `publish_utf8.mjs`, `app/storage/database.py`, `app/api/routes.py`, `dashboard/app.py`.

## 2. مسار البيانات الفعلي الحالي

1. **WebSocket/REST:** `WebSocketManager` في `app/collectors/websocket_manager.py` ينشئ streams ويضع الرسائل في queues مصنفة. `RestClient` يجلب snapshots/universe/OI/Funding.
2. **Normalization:** `app/normalization/binance.py` يحول payloads إلى نماذج `app/models/market.py`.
3. **Runtime consumers:** `MarketRuntime.start()` في `app/runtime.py` ينشئ consumers: critical/trade/derivatives/candle/light/depth، batchers، storage، liquidity، cross-market وREST poller.
4. **التخزين:** `storage_loop()` يجمع micro-batches ثم `Database.save_many()` و`save_liquidity_many()` إلى SQLite/WAL.
5. **محركات التحليل:** TradeFlow/OrderBook/Liquidity/LargeTrade/Liquidation/Derivatives/SpotFutures تحدث `runtime.latest` وqueues والسجلات.
6. **اكتشاف الأحداث 3.1:** task `content-event-scanner` يستدعي `ContentEventService.run()` → `scan()` → `_snapshots()` → `EventDetector.candidates()` → `evaluate()`.
7. **بناء الأدلة:** `ContentEventService._facts()` يبني تسعة facts فقط؛ `EvidenceBuilder.build()` يضيف freshness/readiness/relation/reliability؛ `EventScorer`, `ConflictDetector`, `DuplicateDetector` تقرر الحالة؛ `ContentEventRepository.save_many()` يحفظ الحزمة.
8. **كتابة المسودات 3.2:** task `content-writer-scanner` يستدعي `ContentWriterService.scan()`؛ يقرأ accepted events ثم `generate()` يجلب evidence/score/conflicts، يبني `WritingContext` و`FactRegistry`, يختار `StyleSelector`, يولد عبر `DeterministicTemplateProvider`, ويمر عبر guards ثم `ContentDraftRepository.save()`.
9. **Review Queue 3.3:** task `telegram-review-poller` يستدعي `TelegramReviewService.scan_queue()`؛ ينظف expired/ineligible، يرشح المسودات ويستدعي `ReviewRepository.create()` الذي يحدث العمود إلى `awaiting_review` transactionally.
10. **Approval:** Telegram callback أو Streamlit POST يستدعي `perform("a")`; `approval_gate()` يعيد فحص freshness، facts، quality/compliance، score changes، conflicts، hash وsupersession؛ `ReviewRepository.decide()` يحفظ action ويغير draft إلى `approved_for_publishing` في transaction.
11. **Publisher 3.4:** لا يوجد worker. طلب يدوي إلى `queue-publish` يستدعي `SquarePublisherService.queue()`؛ وطلب يدوي آخر إلى `execute` يستدعي `publish()`.
12. **Final Rendering/UTF-8:** `render_final_post()` يعيد بناء النص من draft+facts، ثم ملف مؤقت UTF-8؛ `publish_utf8.mjs` يقرأه بـfatal TextDecoder ويستدعي `publish()` من مكتبة Binance الرسمية التي تنفذ `fetch` و`JSON.stringify` إلى `/content/add`.

## 3. حالة التشغيل الحالية

| البند | الحالة المثبتة |
|---|---|
| Backend processes | 1 خدمة رئيسية PID 11132، Working Set 234.2MB، Private 220MB؛ launcher صغير PID 6544 |
| Streamlit processes | 1 خدمة رئيسية PID 1316، Working Set 250.5MB، Private 323.6MB؛ launcher صغير PID 12188 |
| Telegram pollers | 1 |
| Telegram | connected=true، configured=true |
| Publisher | configured=true، enabled=false |
| Auto Publish | غير موجود/غير مفعّل |
| الوضع | Manual review + manual publish endpoints؛ النشر متوقف الآن |
| Worker معلق | لا يوجد task فاشل ظاهر؛ content scan بطيء لكنه `scan_in_progress=false` عند اللقطة |
| Queue متراكمة | main=63/المجموع، storage=635/20,000، liquidity=40/500، cross-market=0؛ لا backpressure/drop |
| أخطاء حديثة | Backend لا Exceptions تطبيقية؛ Streamlit يحذر بكثرة من `use_container_width` وسجل ConnectionResetError واحد من client disconnect |
| DB locks | WAL، locking_mode=normal، storage_errors=0؛ لا lock مثبت |
| Exceptions متكررة | لا traceback متكرر حاليًا؛ تحذيرات Streamlit متكررة |
| Memory growth | لا يمكن إثبات trend من لقطة واحدة؛ القيم الحالية ليست شاذة مقارنة بتقارير 3.1–3.3 السابقة (نحو 217–230MB backend) |
| عمليات قديمة | لا خدمة قديمة إضافية؛ عمليتا 3.3MB launchers مرتبطتان بعمليتي الخدمة الحالية |

زمن endpoints المقاس مرة واحدة: `/health` 62ms، events 25ms، drafts 70ms، reviews 22ms، publish records 6ms، و`/market/overview` 806ms.

## 4. حالة قاعدة البيانات

SQLite في WAL، locking normal. الحجم **113,292.94MB**، WAL 28.66MB، page_count=29,009,004، freelist=0. فحص `dbstat` الكامل لم يكتمل خلال نحو 40 ثانية وأُوقف قرائيًا. مؤشرات الحجم: `liquidity_records max(id)=70,536,813`, `market_records=15,055,930`, وكل من basis/lead-lag/cross-market نحو 1,236,521.

| الجدول | العدد |
|---|---:|
| content_events | 39,221 |
| content_event_evidence | 352,989 |
| content_event_score_breakdown | 156,884 |
| content_event_conflicts | 0 |
| content_drafts | 3,388 |
| content_draft_facts | 10,164 |
| content_draft_quality_breakdown | 3,388 |
| content_draft_violations | 0 |
| content_phrase_history | 10,164 |
| content_reviews | 77 |
| content_review_actions | 7 |
| content_review_notifications | 76 |
| content_review_state | 0 |
| content_review_failures | 4 |
| content_publish_records | 4 |
| content_publish_attempts | 2 |

التوزيعات:

- events: accepted 28، duplicate 4,110، expired 6,934، insufficient_data 16,718، rejected 11,433.
- drafts: accepted 3,311، approved_for_publishing 6، review_expired 71. لا awaiting_review أو superseded حاليًا.
- reviews: approved 6، expired 71. لا pending حاليًا.
- review actions: approve 7. failures: unauthorized_streamlit 4. notifications: failed 76.
- publish records: published 2، cancelled 2، publish_failed 0، pending 0.
- attempts: published 2 فقط.
- لا حالة `ready_to_publish` في النموذج الحالي؛ الحالة الرسمية هي `approved_for_publishing`.

سجل Publisher:

1. published، attempt 1، post id `352276269438146`، 2026-08-05 02:15:49Z.
2. cancelled، attempt 0، `draft_stale_or_invalid`.
3. cancelled، attempts 2، `final_rendering_failed`.
4. published، attempt 1، post id `352285620436849`، 2026-08-05 02:53:52Z.

## 5. حالة الكاتب الفعلية

- الكاتب **DeterministicTemplateProvider** وليس Editorial Engine.
- لا LLM مستخدم؛ health يثبت `provider=deterministic`. وجود setting لـLLM لا يعني implementation.
- الأنماط السبعة: `PROFESSIONAL_ANALYTICAL`, `ENGAGING`, `PROFESSIONAL_HUMOR`, `EDUCATIONAL_SATIRE`, `URGENT_BRIEF`, `STORYTELLING`, `NEUTRAL_MARKET_UPDATE`.
- الاختيار: liquidation العالي→urgent، failed breakout→satire أو analytical، large trade→storytelling، multi-evidence→analytical، conflict/incomplete→neutral، critical→urgent، وإلا engaging. حجة `previous` غير مستخدمة فعليًا من `ContentWriterService.generate()`.
- الكاتب يجلب كل evidence من event، لكن `ContextBuilder.top_facts=facts[:3]` فقط، والقالب يعرض هذه الثلاثة. ترتيب evidence يجعلها غالبًا price ثم open_interest ثم funding عندما delta/volume غير متاحين.
- Context يتلقى event id/symbol/market/type/direction/strength/confidence/severity/freshness، supporting/conflicting/unavailable، top facts، warnings، uncertainty، suggested style، forbidden words وallowed symbol.
- لا يصل إليه مباشرة: score breakdown في صياغة القالب، wall distance، depth/bid-ask metrics، spread/slippage، buy/sell volume، trade rate، spot/futures confirmation؛ حتى لو كانت موجودة في runtime.
- الكاتب لا يبني قصة حقيقية؛ يركب headline/hook وقائمة ثلاثة facts وخاتمة ثابتة.
- ظهور `BASIS_ANOMALY` و`LEAD_LAG_SHIFT` لأن `event_type.replace("_", " ")` لا يترجم الاسم. ظهور `price/open_interest/funding` لأن القالب يطبع `fact_type` حرفيًا.
- القوالب في `app/content_engine/writer/engine.py::DeterministicTemplateProvider.generate`.
- آخر 20: متوسط pairwise similarity **82.84%**، أقصى **96.72%**، exact duplicates=0؛ styles: ENGAGING 18، URGENT_BRIEF 2.
- لا Variation Engine فعلي. Phrase history يخزن fingerprints لكنه لا يدخل في generation/selection لمنع التشابه.
- HumorGuard يعمل كحاجز أمان، لكنه لا يولد فكاهة. الأنماط الكوميدية موجودة كعناوين، ولم تظهر في آخر 20.
- توجد صياغات غير تقنية جزئيًا في headline/closing، لكن لا مثال حديث يخلو كليًا من الحقول التقنية في **المسودة الخام**. Final Renderer ينظف النص فقط وقت النشر.

## 6. مدى استفادة الكاتب من استخبارات السوق

الرموز: نعم=مسار فعلي؛ جزئي=قد يؤثر على event أو يوجد supporting raw لكن لا يدخل top facts؛ لا=غير مربوط.

| المصدر | موجود في 3.1 | محفوظ Evidence | يصل Context | قد يظهر في المسودة | الصياغة الحالية |
|---|---|---|---|---|---|
| Price | نعم | نعم | نعم/top fact | نعم | خام `price:`؛ Final Renderer جملة عربية |
| Volume | نعم | نعم | نعم إذا متاح | نعم نظريًا | خام `volume:`؛ Renderer يدعم جملة |
| Trade Rate | في مراحل السوق | لا في `_facts` | لا | لا | — |
| Delta | نعم | نعم | نعم إذا متاح | نعم نظريًا | خام `delta:`؛ Renderer لا يعرضه حاليًا |
| CVD | detector metric divergence فقط | لا كfact مستقل | لا | لا | — |
| Buy/Sell Volume | في TradeFlow | لا | لا | لا | — |
| Open Interest | نعم | نعم | نعم | نعم | خام؛ Renderer جملة عربية |
| Funding | نعم | نعم | نعم | نعم | خام؛ Renderer جملة عربية |
| Liquidations | نعم | نعم | نعم إذا متاح | نعم إن دخل أول 3 | خام؛ Renderer لا يعرضه حاليًا |
| Basis | نعم | نعم | نعم إذا متاح | نادرًا بسبب top3 | خام `basis:` |
| Lead/Lag | نعم | نعم | نعم إذا متاح | نادرًا | خام `lead_lag:` |
| Spot Confirmation | cross evidence score للDetector | لا كfact | لا | لا | — |
| Futures Confirmation | ضمن source_market فقط | جزئي | market يصل | يظهر `futures` تقنيًا | اسم سوق إنجليزي |
| Order Book Imbalance | في محركات السوق | لا | لا | لا | — |
| Depth Imbalance | موجود upstream | لا | لا | لا | لا |
| Bid/Ask Ratio | موجود upstream جزئيًا | لا | لا | لا | — |
| Wall Strength | نعم | نعم | نعم إذا متاح | ممكن | خام `wall_strength:` |
| Wall Distance | upstream | لا | لا | لا | — |
| Liquidity Vacuum | detector event/score | لا كقيمة vacuum في facts | نوع الحدث فقط | اسم الحدث | اسم تقني بعد replace |
| Large Trades | detector count | لا كfact مستقل | نوع الحدث فقط | headline/style | لا تفاصيل بشرية |
| Spread | upstream | لا | لا | لا | — |
| Slippage | upstream | لا | لا | لا | — |
| Data Readiness | نعم | محفوظ في Evidence/event | supporting/unavailable | يؤثر لا يظهر مباشرة | uncertainty عامة |
| Freshness | نعم | نعم | نعم | يؤثر على القبول | لا قيمة عمر في النص |
| Conflicts | نعم | جدول/علاقات؛ الجدول الحالي صفر | نعم | جملة تحذير | بشرية |
| Score Breakdown | نعم ومحفوظ | جدول مستقل | يُجلب في `generate` لكن لا يستخدم Context/template | لا | — |

## 7. الأسباب المثبتة لعدم ظهور المنشورات أحيانًا

1. **Freshness:** events تنتهي بعد 300s تقريبًا؛ المراجعة/Publisher يرفضان draft/event القديم. مثبت بـ71 expired reviews وسجلي cancelled.
2. **Review Queue capacity/expiry تاريخيًا:** pending قديم كان يشغل الحد 5؛ الكود الحالي يستدعي `_expire_ineligible_reviews()` قبل الإدراج. الملف: `telegram_review/service.py`.
3. **حالة JSON القديمة تاريخيًا:** العمود تغيّر إلى awaiting لكن repository كان يعيد payload status القديم؛ الكود الحالي يضمّن `{"status": r.status}` في `writer/repository.py`.
4. **API pagination/UI:** Streamlit يطلب 100 فقط؛ DB فيها 3,388 drafts. العنصر الأقدم خارج أحدث 100 لا يظهر.
5. **Filters:** Writer لا يأخذ إلا accepted/fresh/ready/score؛ Review يطبق quality/engagement/originality/event/confidence والعمر والحجم 5.
6. **Duplicate suppression:** `event_has_style()` يمنع إعادة نفس style للحدث، و3.1 يخزن duplicate status بكثرة.
7. **Approval state:** Publisher لا يقبل إلا `approved_for_publishing`; accepted/awaiting لا يكفي.
8. **Publisher state:** enabled=false حاليًا ولا worker تلقائي؛ حتى approved لا يُنشر بلا طلبي queue+execute.
9. **Streamlit caching:** fetch TTLs قصيرة قد تسبب تأخرًا بصريًا مؤقتًا، لا فقدًا دائمًا.

لا دليل حالي على database lock أو exception مخفي كسبب لاختفاء العناصر.

## 8. أسباب تعليق النظام ومسارات البطء

- **أبطأ مسار مثبت:** `ContentEventService.scan()`=11.4s؛ يفحص snapshots ويجلب/يبني/يسجل آلاف المرشحين في loop.
- **أبطأ endpoint مقاس:** `/market/overview?limit=100`=806ms. البقية 6–70ms.
- **Writer:** 538ms scan، 690ms generation في اللقطة؛ مقبول لكنه synchronous داخل scanner lock.
- **Review scan:** لا metric مدة scan مستقلة؛ `review_processing_duration_ms` يقيس callbacks فقط وكان صفرًا.
- **Publisher scan:** لا يوجد scan/worker؛ execute قد يحجز HTTP request حتى 45s × 3 + backoff.
- **SQL:** لا slow-query instrumentation. الفهارس مناسبة للحالات/الأوقات/ids. `dbstat` على ملف 113GB لم ينه خلال ~40s؛ الحجم نفسه خطر I/O.
- **High-watermarks:** storage 997/20,000، cross-market 530/10,000، current queues منخفضة وصفر drops.
- **Streamlit blocking:** كل `requests.get/post` synchronous داخل UI thread، timeout 3/15/20s. صفحة واحدة تجلب عدة endpoints وتسلسل drafts/facts؛ أي backend بطئ يجمد rerun.
- **Transactions:** `_write_lock` عالمي لكل كتابة؛ ContentEvent وDraft/Review/Publisher transactions تسلسلية. لا transaction طويلة مثبتة الآن، لكن التنافس مع 635 storage queue وDB الضخمة محتمل.
- **Retries:** Publisher حتى 3 × 45s؛ REST/WebSocket backoff؛ Telegram polling network loop. لا polling conflict (instance=1).
- **Streamlit logs:** تحذير `use_container_width` متكرر جدًا وConnectionResetError واحد؛ يسبب ضوضاء لا تعليقًا مؤكدًا.
- **Memory:** لا نمو غير طبيعي مثبت. يلزم time series حديث للحكم.

## 9. حالة Publisher والنشر

- الشرط: DB draft status **بالضبط** `approved_for_publishing`، العمر ≤300s، publisher enabled/key موجود، Final Renderer صالح.
- لا تستخدم `ready_to_publish`.
- النشر يدوي فقط عبر endpointين؛ لا يلتقط أي مسودة تلقائيًا ولا أكثر من مسودة.
- منع التكرار: unique `draft_id` في publish records، per-id lock، والعودة idempotently لـpublished/cancelled.
- السجل: منشوران ناجحان بمعرفين، وسجل stale cancelled، وسجل Unicode/final-render cancelled.
- النص المنشور **لا يطابق `content_drafts.full_text` حرفيًا**؛ Final Renderer يعيد البناء. النص النهائي غير محفوظ، لذا لا توجد auditability كافية.
- UTF-8: المصدر/DB/API سليم، boundary النهائي ملف UTF-8 + fatal TextDecoder واختبار Python/Node ناجح. توجد بيانات drafts تاريخية Mojibake نتجت من عميل PowerShell سابق؛ Renderer يرفضها. لا يمكن القول إن كل البيانات القديمة صُلحت.
- Publisher يغير النص قبل الإرسال: نعم، عمدًا في `renderer.py`.
- لا pending/retry scheduled حاليًا. لا authentication أو rate-limit errors محفوظة.
- Rate limit=100/24h process-local فقط ويُصفّر بعد restart.
- Publisher معطل حاليًا؛ auto publish غير موجود.

## 10. أمثلة فعلية — أحدث 5 مسودات

كل الأمثلة التالية غير منشورة وحالتها الخام `accepted` وقت التدقيق.

### 1) LEAD_LAG_SHIFT / LDOUSDT

- event `0e607fa192ad98b4cb30c4ff43541ba3`, accepted، score 75، confidence 94.
- الأدلة: price=0.281؛ delta/volume unavailable؛ open_interest=59,027,330؛ funding=-0.00010853؛ liquidations/wall unavailable؛ basis=-0.03692327؛ lead_lag=100. كلها المتاحة fresh/supports.
- style ENGAGING؛ quality 96.875؛ factual 100؛ compliance 100؛ not published.

```text
حركة تستحق الانتباه على $LDO

رصد المحرك حدث LEAD LAG SHIFT في سوق futures.

ما الذي ظهر في الأدلة؟
• price: 0.281
• open_interest: 59,027,330
• funding: -0.00010853

الأدلة متماسكة نسبيًا.

راقب اتساق الأدلة التالية؛ السوق يرسل إشارات لكنه لا يوقّع ضمانات.

#LDO #CryptoAnalysis #MarketUpdate #Futures
```

### 2) LEAD_LAG_SHIFT / EPICUSDT

- event `86eb6e231dd2cd72dd1322fde1c318bf`, accepted، score 100، confidence 94.
- الأدلة: price=1.095142154؛ OI=11,299,854؛ funding=0.00005؛ liquidations=65.913؛ basis=-0.050196؛ lead_lag=100؛ delta/volume/wall unavailable.
- style URGENT_BRIEF؛ quality 96.875؛ factual/compliance 100؛ not published.

```text
🚨 تحديث سريع على $EPIC

رصد المحرك حدث LEAD LAG SHIFT في سوق futures.

• price: 1.09514215
• open_interest: 11,299,854
• funding: 0.00005
الأدلة متماسكة نسبيًا.

راقب اتساق الأدلة التالية؛ السوق يرسل إشارات لكنه لا يوقّع ضمانات.

#EPIC #CryptoAnalysis #MarketUpdate #Futures
```

### 3) BASIS_ANOMALY / ZECUSDT

- event `e034634689eacd6e4d0b8ab7c44aa929`, accepted، score 75، confidence 94.
- الأدلة: price=512.5856687؛ OI=483,947.398؛ funding=0.00007032؛ basis=-0.0916224؛ lead_lag=0؛ البقية unavailable.
- style ENGAGING؛ quality 96.875؛ factual/compliance 100؛ not published.

```text
حركة تستحق الانتباه على $ZEC

رصد المحرك حدث BASIS ANOMALY في سوق futures.

ما الذي ظهر في الأدلة؟
• price: 512.58566867
• open_interest: 483,947.398
• funding: 0.00007032

الأدلة متماسكة نسبيًا.

راقب اتساق الأدلة التالية؛ السوق يرسل إشارات لكنه لا يوقّع ضمانات.

#ZEC #CryptoAnalysis #MarketUpdate #Futures
```

### 4) LEAD_LAG_SHIFT / HOMEUSDT

- event `af96b9b5e2e6482d7d0c963acbb3cb18`, accepted، score 75، confidence 94.
- الأدلة: price=0.00997385؛ OI=1,752,593,208؛ funding=-0.01213896؛ basis=-2.20206؛ lead_lag=100؛ البقية unavailable.
- style ENGAGING؛ quality 96.875؛ factual/compliance 100؛ not published.

```text
حركة تستحق الانتباه على $HOME

رصد المحرك حدث LEAD LAG SHIFT في سوق futures.

ما الذي ظهر في الأدلة؟
• price: 0.00997385
• open_interest: 1,752,593,208
• funding: -0.01213896

الأدلة متماسكة نسبيًا.

راقب اتساق الأدلة التالية؛ السوق يرسل إشارات لكنه لا يوقّع ضمانات.

#HOME #CryptoAnalysis #MarketUpdate #Futures
```

### 5) LEAD_LAG_SHIFT / ZECUSDT

- event `f077a0e56da575cc30162a06718ae354`, accepted، score 75، confidence 94.
- الأدلة: price=512.8438475؛ OI=483,793.722؛ funding=0.0000709؛ basis=-0.0526321؛ lead_lag=70.2687؛ البقية unavailable.
- style ENGAGING؛ quality 96.875؛ factual/compliance 100؛ not published.

```text
حركة تستحق الانتباه على $ZEC

رصد المحرك حدث LEAD LAG SHIFT في سوق futures.

ما الذي ظهر في الأدلة؟
• price: 512.84384753
• open_interest: 483,793.722
• funding: 0.0000709

الأدلة متماسكة نسبيًا.

راقب اتساق الأدلة التالية؛ السوق يرسل إشارات لكنه لا يوقّع ضمانات.

#ZEC #CryptoAnalysis #MarketUpdate #Futures
```

## 11. المشكلات المؤكدة

### Critical

1. **نمو SQLite إلى 113.3GB**
   - السبب: تخزين كثيف تاريخي؛ `liquidity_records max(id)≈70.5M`, market≈15.1M، freelist=0.
   - الأثر: خطر نفاد القرص، بطء scans/backup/startup وI/O contention.
   - المكان: `Database.save_liquidity_many`, `runtime.liquidity_loop`, retention policy.
   - النوع: تصميم بيانات/تشغيل. يؤثر على الاستقرار؛ غير مباشر على جودة/النشر.

2. **لا يوجد Auto Publisher رغم أن هدف المشروع يطلب النشر التلقائي**
   - السبب: 3.4 exposes manual queue/execute endpoints فقط ولا task في runtime؛ enabled=false حاليًا.
   - الأثر: النظام لا يحقق الهدف end-to-end دون تدخل.
   - المكان: `app/runtime.py`, `square_publisher/service.py`, `api/routes.py`.
   - النوع: نقص تصميم/تنفيذ. يؤثر مباشرة على النشر.

### High

1. **الكاتب قالب تقني عالي التشابه**: 82.84% متوسط؛ 18/20 ENGAGING؛ أسماء event/facts خام. السبب `DeterministicTemplateProvider` + top3 ثابتة. يؤثر مباشرة على جودة المنشور.
2. **Final text غير محفوظ**: Publisher يغير draft ثم لا يحفظ payload المرسل أو link/response code. يمنع التدقيق والمطابقة. `renderer.py`, `service.py`, publish schema.
3. **فشل كل Telegram notifications المحفوظة (76/76)**: السبب الخارجي الدقيق غير محفوظ؛ Telegram poller متصل الآن، لكن delivery غير مثبت. يؤثر على review automation.
4. **Content scan أطول من interval**: 11.4s مقابل 10s. لا يتداخل بسبب lock، لكنه قد يصبح continuous scan ويضغط DB/CPU. `ContentEventService.scan/_snapshots/save_many`.
5. **Evidence coverage ناقصة**: عدة مصادر مهمة upstream لا تصل للكاتب؛ `_facts()` تسعة حقول فقط وtop3. يؤثر على جودة/تنوع السرد.

### Medium

1. Rate limiter process-local ويُصفّر عند restart؛ لا scheduler دائم لـretry_scheduled.
2. Image publishing غير مربوط بالخدمة رغم وجود سكربت Binance الرسمي في runtime.
3. Streamlit يقوم بطلبات synchronous كثيرة في UI thread وقد يجمد حتى timeouts 20s.
4. Pagination=100 يخفي drafts الأقدم من الصفحة.
5. Streamlit deprecation warnings متكررة؛ ConnectionResetError واحد.
6. البيانات التاريخية تحوي drafts Mojibake من عميل PowerShell قديم؛ Renderer يرفضها لكنه لا يصلحها.
7. `final_rendering_failed` التاريخي يحمل attempts=2 رغم عدم إرسال شبكة؛ semantics غير دقيقة للسجل القديم.

### Low

1. README ووثائق الخطة قديمة وتقول إن 3.3/3.4 غير منفذة.
2. `content_review_state` فارغ، وnotification لا يحفظ سبب الخطأ.
3. أسماء market/hashtags إنجليزية في المسودات الخام.

## 12. ما نُفذ ولا يحتاج إعادة بناء

- collectors/normalization وWebSocket lifecycle والqueues/backpressure.
- local order book/resync وفصل Spot/Futures.
- محركات TradeFlow/Liquidity/LargeTrades/Liquidations/Derivatives/Basis/LeadLag.
- بنية Evidence model مع freshness/readiness/relation/provenance.
- Content event scoring/conflict/duplicate gates والجداول والفهارس.
- FactRegistry وConsistency/Compliance/Humor guards كمكونات أمان.
- ReviewRepository transactions، Approval Gate، expiry/invalidation، authorization source separation.
- Publisher idempotency/unique draft lock، secret isolation، auth no-retry، UTF-8 fatal boundary.
- FastAPI/Streamlit الفصل؛ الواجهة تقرأ API ولا تصل DB مباشرة.

## 13. مقارنة بالهدف

> “نظام استخبارات سوق يختار الأحداث المهمة تلقائيًا، ويحوّل مخرجاته المحدثة إلى منشورات عربية احترافية وجذابة ومتنوعة، ثم ينشرها تلقائيًا على Binance Square، مع بقاء المستخدم متابعًا فقط.”

- **تحقق:** جمع وتحليل السوق، اختيار events تلقائيًا، evidence/freshness/scoring، كتابة مسودات آلية، fact/compliance، مراجعة واعتماد، نشر Square نصي يدوي ناجح وidempotent.
- **تحقق جزئيًا:** العربية صحيحة تقنيًا في Final Renderer، لكن المسودات الخام تقنية ومتكررة؛ الاستفادة من intelligence محدودة؛ Review آلي الإدراج لكن notifications فاشلة.
- **لم يتحقق:** نشر تلقائي، Writer تحريري متنوع، تغطية كاملة للأدلة، حفظ النص النهائي/response/link، image path، تشغيل آلي مستقر 20 دقيقة للنسخة النهائية.
- **الموانع الحالية:** Publisher لا worker ومعطل، الكاتب قالب ثابت، Evidence bridge ناقص، review notifications فاشلة، DB ضخمة قد تهدد الاستقرار.

## 14. التوصية الفنية — دون تنفيذ

لا يُنصح بهدم المراحل 1–3.1 أو إعادة بناء Review/Publisher من الصفر. أقل تغيير يحقق الهدف:

1. **أولًا حماية التشغيل:** سياسة retention/aggregation فعلية لجداول السوق والسيولة، مع قياس نمو القرص؛ تنفيذ الصيانة لاحقًا بخطة منفصلة ونسخة احتياطية، لا ضمن إصلاح الكاتب.
2. **إعادة تصميم Writer/Bridge فقط:** توسيع Evidence DTO إلى مجموعة مختارة حسب event type، ثم Editorial Renderer deterministic غني أو LLM provider اختياري خلف نفس Fact/Compliance gates. لا تغير Event Engine.
3. **حفظ `rendered_text`, hash, response_code, share_link` في سجل النشر** قبل/بعد الإرسال لضمان auditability.
4. **إصلاح Telegram notification observability** وحفظ error category آمن، ثم اختبار delivery.
5. **إضافة Auto Publisher worker صغير ومعطل افتراضيًا:** يلتقط أحدث `approved_for_publishing` فقط transactionally، مع persistent rate/retry schedule وfeature flag. لا تربطه بزر Approval مباشرة.
6. **فصل UI عن workflow أكثر:** Streamlit يعرض ويستدعي API فقط كما الآن، لكن لا يُستخدم كscheduler ولا يحتفظ بهوية مدخلة يدويًا.

الخلاصة: المطلوب **إصلاح محدود للتخزين + إعادة تصميم Writer/Final-render audit + worker نشر صغير**، وليس إعادة بناء المشروع أو المراحل المستقرة.

## 15. منهجية وحدود التدقيق

- لم تُؤخذ عينة memory زمنية جديدة، لذلك لا يُدّعى غياب leak على المدى الطويل.
- لا توجد slow-query telemetry؛ زمن SQL التفصيلي غير متاح. محاولة `dbstat` الكاملة أُوقفت بعد بطء واضح دون كتابة.
- لا يمكن جلب نص أول منشور من Binance من الكود المحلي؛ DB يحفظ post id لا share link ولا rendered text.
- العدادات process-local في health تبدأ من آخر restart، بينما أعداد DB تاريخية.
- لم تُشغل migrations أو تغييرات أو نشر أثناء هذا التدقيق.
