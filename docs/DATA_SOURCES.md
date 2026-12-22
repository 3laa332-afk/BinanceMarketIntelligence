# مصادر البيانات

كل المصادر رسمية وعامة ولا تحتاج API key:

| السوق | البيانات | المصدر |
|---|---|---|
| Spot | aggTrade, bookTicker, kline | `wss://stream.binance.com:9443` |
| Spot | exchangeInfo, 24h ticker, depth snapshot | `https://api.binance.com/api/v3` |
| USD‑M market | aggTrade, kline, markPrice, forceOrder | `wss://fstream.binance.com/market/stream` |
| USD‑M public book | bookTicker | `wss://fstream.binance.com/public/stream` |
| USD‑M | exchangeInfo, 24h ticker, depth, openInterest, fundingRate | `https://fapi.binance.com/fapi/v1` |
| Global market | BTC dominance, total market capitalization, and 24-hour market-cap change for liquidity-regime context | CoinGecko `/api/v3/global` |
| Tether | USDT market capitalization, used to derive USDT dominance | CoinGecko `/api/v3/coins/markets?vs_currency=usd&ids=tether` |

فصلت واجهة Binance الحالية market streams عن public book streams؛ لذلك يدير النظام
اتصالين مستقلين لـUSD‑M ويعرض حالتهما في `/diagnostics/streams`. المسارات معزولة في
collectors. يطبق العميل timeout وbackoff و`Retry-After`. `forceOrder`
يعرض snapshots المنشورة للتصفيات فقط؛ وقد لا يمثل كل نشاط داخلي. Long/short ratios
والتاريخ الموسع وtaker volume موثقة كامتداد لاحق ولم تُصطنع لها بيانات.

`forceOrder` هو تدفق USD-M عام محدود: يدفع أحدث أمر تصفية للرمز ضمن فترة
التحديث التي تحددها Binance، ولذلك لا يُعامل كسجل شامل لكل عمليات التصفية.
الحقول المستخدمة هي `E` و`o.s` و`o.S` و`o.p` و`o.ap` و`o.q` و`o.z`
و`o.X` و`o.f` و`o.T`. أمر `SELL` هو أمر إغلاق قسري لمركز Long، وأمر
`BUY` هو إغلاق قسري لمركز Short.

`aggTrade` يمثل صفقات مجمعة لأمر taker واحد. الحقل `m=true` يعني أن المشتري
maker، وبالتالي الجانب العدواني هو البيع؛ و`m=false` يعني شراءً عدوانيًا.

`GET /fapi/v1/openInterest` مصدر snapshot عام، لكنه لا يوفر تغيرًا زمنيًا
بذاته؛ يبني النظام التاريخ محليًا وبوتيرة Deep Tier. سجل Funding العام يستخدم
`/fapi/v1/fundingRate`، بينما Mark Price وFunding الحالي يصلان من
`markPriceUpdate`.

مراجع رسمية:

- https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams
- https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams
- https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api
- https://docs.coingecko.com/reference/coins-markets
- https://docs.coingecko.com/reference/global


## News Intelligence feeds and market-reaction study

The on-demand and scheduled RSS reader uses publisher feeds:

- CoinDesk: `https://www.coindesk.com/arc/outboundfeeds/rss/`
- Cointelegraph: `https://cointelegraph.com/rss`
- Decrypt: `https://decrypt.co/feed`

Feed title, source, URL, publication time, heuristic category, mapped asset mentions, duplicate status, and classification confidence are stored in SQLite. A missing publisher event time remains null. RSS `published_at` is used only as a labeled proxy in optional Binance event-window measurements. Returns, high/low range, realized hourly volatility, quote-volume change, and (for altcoins) relative return against BTCUSDT are temporal associations, never causal attribution. BTCUSDT is a market proxy, not a total-market index.

Kline windows use the existing `PublicRestClient` and Binance public endpoints documented above. The reader performs no authenticated requests. Feeds were reachable with HTTP 200 during the 2026-12-04 implementation check; individual feed availability can change.
