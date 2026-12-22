# المعمارية

تتدفق رسائل Binance العامة إلى `WebSocketManager` ثم queue محدودة، ويحوّلها
normalizer إلى نماذج Pydantic موحدة. يستهلك runtime النماذج ويحدث محركات trade flow
والسيولة والمشتقات والتصفيات، ثم يخزن القياسات والأحداث في SQLite ويعرض أحدث الحالة عبر
FastAPI. تقرأ Streamlit من API فقط. `AlertManager` يسجل كل قرار إرسال أو منع، ثم يستخدم
Telegram اختياريًا.

كل سوق يحمل `market_type` مستقلًا. لا توجد وحدة مصادقة أو طلبات POST إلى Binance ولا
أي مسار أو نموذج أمر تداول. الإغلاق يوقف المنتجين، يفرغ queue، ثم يغلق REST وقاعدة البيانات.

## المراقبة الديناميكية

يجلب `MarketUniverseManager` معلومات Spot وFutures ويقبل أزواج quote المطلوبة في حالة
TRADING فقط، وعقود PERPETUAL لـUSD‑M. تجمع طبقة Light ticker وbook ticker جماعيًا عبر
REST وتخزن snapshots دورية. يرتب `DynamicSymbolSelector` الرموز مع حد سيولة، ويثبت
`PINNED_WATCHLIST` ويطبق residence/hysteresis.

تُقسم Deep streams إلى مجموعات. تمر aggTrade والتصفيات عبر high-priority queue وتُجمع
aggTrade رقميًا كل ثانية مع حفظ الحجم والجهة والعدد وأكبر صفقة. تمر kline وmark price
عبر normal queue مع downsampling. طبقة `advanced` مصنفة فقط؛ Multi-Level Depth مؤجل.
