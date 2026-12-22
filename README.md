# Binance Market Intelligence

## المرحلة 3.5 — Editorial Intelligence

مكتملة برمجيًا: اختيار أدلة موثقة، استراتيجية وأسلوب متنوعان، نص عربي نهائي موحد، بوابات حقائق وامتثال وUnicode وتنوع، وعرض تحريري مع pagination. يدعم Publisher أوضاع `AUTO` و`MANUAL_REVIEW` و`PAUSED`؛ يحدد إعداد التشغيل الحي الوضع الفعلي. لا ينفذ النظام صفقات.

## المرحلة 3.1 — اكتشاف أحداث المحتوى

محرك القراءة فقط مفعّل افتراضيًا عبر `CONTENT_ENGINE_ENABLED=true`، ويمكن تعطيله بالقيمة `false`. الفاصل الافتراضي عشر ثوان ويمكن ضبطه عبر `CONTENT_ENGINE_SCAN_INTERVAL_SECONDS`.

تظهر النتائج في تبويب **أحداث تستحق النشر**، أو عبر:

- `GET /api/content-events`
- `GET /api/content-events/{event_id}`
- `GET /api/content-events/{event_id}/evidence`
- `GET /api/content-events/stats`
- `GET /api/content-events/health`

تكتشف هذه المرحلة أحداثًا وصفية وتبني حزم أدلة قابلة للمراجعة. مراحل الكاتب والمراجعة والنشر موضحة أدناه، ويعتمد تشغيلها على الإعدادات الحية.

نظام مراقبة واستخبارات سوق **للقراءة فقط** يعتمد على بيانات Binance العامة في Spot
وUSD‑M Futures. لا ينفذ صفقات، ولا يطلب مفتاح Binance، ولا يصل إلى حسابات المستخدمين.

## ما يعمل في MVP

- تدفقات `aggTrade` و`bookTicker` و`kline` لكلا السوقين، و`markPrice` و`forceOrder`
  للعقود الدائمة.
- جلب Open Interest وFunding دوريًا من REST العام.
- Buy/Sell volume وDelta وCVD ومعدل الصفقات وvolume z-score والصفقات الكبيرة.
- Spread وbest bid/ask وimbalance وmicroprice، ونواة دفتر محلي مع كشف sequence gaps.
- تفسير price/OI، وكشف robust للشذوذ واندفاع التصفيات.
- SQLite، تنبيهات Telegram اختيارية مع cooldown، ومراقبة مستويات BTC.D وUSDT.D العامة
  وتنبيهات قفزات الحجم، وFastAPI، ولوحة Streamlit عربية.
- Health/readiness/staleness، تراجع تلقائي، ping/pong، queue محدودة، وretention.
- Dynamic Mode يكتشف جميع أزواج USDT النشطة ويطبق مراقبة Light جماعية وDeep محدودة.
- `PINNED_WATCHLIST` تبقى عميقة دائمًا مع توافق إعداد `WATCHLIST` القديم.
- Universe وترتيب تفسيري وtiers وAPI pagination وqueues منفصلة مع micro-batching.

تستخدم اتصالات SQLite وضع WAL و`NORMAL` وذاكرة مؤقتة محدودة بـ64 MiB لكل اتصال،
ومهلة انتظار كتابة 15 ثانية. تُحفظ قياسات السوق الخام عالية التواتر في قاعدة
`TELEMETRY_DATABASE_URL` المنفصلة عن قاعدة الأحداث والمسودات، ويُقصر عامل التخزين
الدفعات على خمس سجلات؛ وتُسجل الدوال التي تحتجز قفل الكتابة أكثر من 500ms. تعمل
سياسة التنظيف كل ساعة على دفعات من 500 سجل: تحتفظ بقياسات السوق الخام ساعة واحدة،
وبالتنبيهات وتفاصيل أدلة الأحداث 30 يومًا، مع إبقاء ملخصات الأحداث والمسودات
والمراجعات وسجلات النشر للمراجعة.
لتقليص مساحة الملف بعد التنظيف، أوقف خدمة الـ API وخذ نسخة احتياطية قبل تنفيذ
`VACUUM`؛ لا تشغّله أثناء عمل الخدمة.

التصنيف buy/sell هو **جهة المتداول الآخذ للسيولة** المستنتجة من حقل maker المنشور؛
ولا يكشف هوية أي متداول. درجات الاستخبارات تفسيرية وليست احتمال ربح أو توصية مالية.

## تشغيل Windows PowerShell

## التشغيل بضغطة واحدة

لا تحتاج إلى فتح PowerShell أو تفعيل البيئة يدويًا:

1. اضغط مرتين على `START_BMI.bat`.
2. انتظر رسالة نجاح الجاهزية؛ ستفتح لوحة المراقبة تلقائيًا.
3. عند الانتهاء اضغط مرتين على `STOP_BMI.bat`.
4. استخدم `RESTART_BMI.bat` لإعادة التشغيل، أو `STATUS_BMI.bat` لعرض الحالة.

المشغّل ينشئ `.venv` و`.env` عند الحاجة، ويثبت التبعيات في أول تشغيل أو عند تغير
`pyproject.toml` فقط. لا يستبدل إعدادات `.env` الصحيحة ولا يعرض محتواها. تحفظ السجلات
داخل `logs\`، وتحفظ PIDs التي يملكها المشروع داخل `runtime\bmi-state.json`.

لإنشاء اختصارات Start وStop وRestart على سطح المكتب مرة واحدة:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\create_desktop_shortcuts.ps1
```

لمنع فتح المتصفح تلقائيًا:

```powershell
.\START_BMI.bat -NoBrowser
```

إذا فشل التشغيل تبقى نافذة Batch مفتوحة وتعرض السبب وآخر سطور السجلات. افحص أيضًا
`STATUS_BMI.bat` و`logs\backend-error.log` و`logs\dashboard-error.log`. لا يغلق المشغّل
برنامجًا آخر يحتل المنفذ 8000 أو 8501؛ سيعرض PID الخاص به لتغلق البرنامج بنفسك.

## التشغيل اليدوي

```powershell
cd C:\Users\3laa\Desktop\BAINAC\BinanceMarketIntelligence
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dashboard,dev]"
Copy-Item .env.example .env
python -m app.main
```

افتح `http://127.0.0.1:8000/docs`. وفي نافذة ثانية:

```powershell
cd C:\Users\3laa\Desktop\BAINAC\BinanceMarketIntelligence
.\.venv\Scripts\Activate.ps1
streamlit run dashboard\app.py
```

ثم افتح `http://127.0.0.1:8501`. للاختبارات: `pytest -q`. ويمكن تشغيل API عبر
`.\scripts\run.ps1` واللوحة عبر `.\scripts\run-dashboard.ps1`.

## Docker (اختياري)

```powershell
Copy-Item .env.example .env
docker compose up --build
```

الإعدادات موثقة في `.env.example`. إذا كان Telegram معطلًا أو بياناته ناقصة يستمر
النظام طبيعيًا بلا إرسال. اجعل `API_HOST=0.0.0.0` فقط عندما تحتاج وصولًا شبكيًا واعتمد
جدار حماية مناسبًا.
# Stage 3.2 content writer

The writer is enabled with `CONTENT_WRITER_ENABLED=true`. Its default and offline provider is `deterministic`; choose a provider with `CONTENT_WRITER_PROVIDER`, and choose `SHORT`, `MEDIUM`, or `LONG` through `CONTENT_WRITER_DEFAULT_LENGTH` or the generation endpoint. Drafts are available at `GET /api/content-drafts`; inspect facts/quality through the nested endpoints, or create a style variant with `POST /api/content-events/{event_id}/generate-draft?style=PROFESSIONAL_ANALYTICAL&length=MEDIUM`.

The writer itself does not publish. Approved drafts are handed to the independent Binance Square Publisher.

## Stage 3.3 Telegram review

Set `TELEGRAM_REVIEW_ENABLED=true`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_IDS`, and `TELEGRAM_ALLOWED_CHAT_IDS` in `.env`, then restart with the official START script. Both allowlists are mandatory. Stop using the official STOP script. Without complete settings, Telegram review remains disabled while the backend continues normally.

Authorized commands are `/start`, `/reviews`, `/approved`, `/rejected`, `/writer_status`, and `/help`. Review buttons support approval, rejection, style/length revisions, evidence/facts, preferred selection, and defer. Review states include pending, viewed, approved, rejected, revision requested, deferred, expired, superseded, and invalidated.

In `MANUAL_REVIEW`, an authorized reviewer approves drafts before the independent Publisher consumes them. In `AUTO`, the operations worker applies the approval gate automatically and eligible drafts can publish without a human review action; `PAUSED` stops publishing. Check live runtime settings before relying on a particular workflow.

## Production V1 Binance Square publishing

Publishing is eligibility-driven and has no internal daily, weekly, hourly, or fixed-interval
post quota. Every approved, fresh, fact-safe, compliant, Unicode-safe draft may publish when
its draft, event, final hash, normalized text, and material event fingerprint have not already
been published. Binance platform throttling remains temporary and uses bounded backoff;
authentication failures are not retried.


## Current scope and documentation

The codebase has live market collection, evidence-based intelligence, deterministic content drafting, review workflows, and a Square publisher. The standalone historical Chart Studio, News Intelligence, Image Studio, editorial calendar, and immutable outcome journal described in the product vision are not yet complete. See [the current audit](docs/PROJECT_AUDIT.md) for source-verified scope and constraints.

- [Architecture](docs/ARCHITECTURE.md)
- [Project audit](docs/PROJECT_AUDIT.md)
- [Development roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [Content engine](docs/CONTENT_ENGINE.md)
- [Chart engine](docs/CHART_ENGINE.md)
- [Square publishing guide](docs/PUBLISHING_GUIDE.md)
- [Test results](docs/TEST_RESULTS.md)
