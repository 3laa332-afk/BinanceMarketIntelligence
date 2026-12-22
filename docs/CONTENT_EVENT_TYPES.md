# أنواع أحداث المحتوى

تنفذ المرحلة 3.1 الأنواع: `BREAKOUT_ATTEMPT`, `FAILED_BREAKOUT`, `LIQUIDATION_BURST`, `OPEN_INTEREST_EXPANSION`, `OPEN_INTEREST_FLUSH`, `SPOT_FUTURES_DIVERGENCE`, `BASIS_ANOMALY`, `LEAD_LAG_SHIFT`, `ORDER_BOOK_WALL`, `LIQUIDITY_VACUUM`, `LARGE_TRADE_CLUSTER`, `CVD_PRICE_DIVERGENCE`, `VOLUME_EXPANSION`, `FUNDING_EXTREME`, `MULTI_EVIDENCE_MARKET_EVENT`.

التعريفات العربية الوصفية المركزية موجودة في `app/content_engine/event_detector.py`. لا يعني الاتجاه أمرًا أو توصية، ولا توجد مفردات مراكز أو دخول أو وقف أو أهداف في النموذج.

الكاشف الأولي يصدر المرشح فقط عندما توجد عتبة رقمية في المخرج الحالي. الأنواع التي تتطلب تاريخًا/منطقة فنية (ومنها الاختراق والفشل والحدث المركب) موجودة في العقد والتعريفات، ولا تصدر حتى تتوفر نافذة وbaseline كافيان بدل اختلاق إشارة.
