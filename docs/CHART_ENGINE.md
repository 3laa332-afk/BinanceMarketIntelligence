# Chart Intelligence and Studio

## Live data contract

`ChartIntelligenceService` uses `PublicRestClient.klines`; there is no parallel Binance collector. Supported intervals are 15m, 1h, 4h, 1d, and 1w. Analysis excludes unfinished candles, rejects malformed OHLC rows, sorts and deduplicates timestamps, and requires at least 210 completed candles. Chart PNG and JSON evidence share a stable report identifier and are stored under `data/charts`.

## Indicators and signal rules

The chart includes EMA 20/50/200, RSI(14), MACD(12,26,9), ATR(14), VWAP, quote volume, relative volume, and three-candle pivot support/resistance. A directional setup requires ordered EMA alignment, price beyond EMA20, RSI in the configured directional band, MACD agreement, a closed-candle break of the preceding 20-candle range, and quote volume at least 1.2 times the prior 20-candle mean. Entry, ATR-based invalidation, and targets are absent when the rule is not met.

Signal strength is the share of six declared technical checks that pass. It is a rule score, not a probability or a back-tested win rate. Entry confirmation additionally checks higher timeframes: 15m checks 1h/4h, 1h checks 4h/1d, 4h checks 1d/1w, and 1d checks 1w. If none of the available higher frames confirms the primary trend, the trade levels are withheld.

## Structure heuristics

- Swing points use five-candle fractal pivots; pivots become confirmed only after two following candles.
- Trendlines join the last two confirmed pivots and extend their measured slope. They are descriptive lines, not support guarantees.
- Supply/demand candidates require an opposing origin candle followed by three candles moving at least 1.5 ATR in one direction. Active zones are reported only when the last close is within the zone plus 0.1 ATR.
- Liquidity pools require two or more confirmed pivots within 0.15 ATR. A sweep candidate requires the latest candle to trade through a pool and close back across it. Stop-hunt terminology is explicitly labeled candidate, not intent.
- BOS/CHoCH require a close crossing the latest confirmed swing and a compatible prior swing direction. False-break candidates require a same-candle wick beyond one of the last five pivots and a close back inside.
- The 100-candle volume profile allocates each candle's quote volume evenly over its low/high price bins. This is an approximation because Binance klines do not expose volume-at-price.
- Accumulation/distribution candidates require a 20-candle range no wider than 6% and mean quote volume no greater than 85% of the preceding 40-candle mean. The label describes those measured conditions only.

## Rendering and review

The PNG renders candles, volume, moving averages, support/resistance, active zones, pivot pools, trendlines, RSI, MACD, and confirmed trade levels. Every signal and structure result is exposed in JSON with its rule basis. Chart and news-backed drafts pass through the current content writer and manual review system. They are not auto-published.

## Known limits

These heuristics are not exchange order-book liquidity, footprint data, or strategy validation. Higher-timeframe requests add Binance REST calls. Newly listed symbols may not have enough weekly history. The UI marks price/structure as descriptive evidence; it does not execute trades.
