from datetime import UTC, datetime, timedelta

import pytest

from app.universe.manager import MarketUniverseManager
from app.universe.selector import DynamicSymbolSelector


class FakeRest:
    def __init__(self):
        self.generation = 1

    async def exchange_info(self, market):
        symbols = [
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                "contractType": "PERPETUAL",
            },
            {
                "symbol": "STOPUSDT",
                "status": "BREAK",
                "baseAsset": "STOP",
                "quoteAsset": "USDT",
                "contractType": "PERPETUAL",
            },
            {
                "symbol": "ETHBTC",
                "status": "TRADING",
                "baseAsset": "ETH",
                "quoteAsset": "BTC",
                "contractType": "PERPETUAL",
            },
        ]
        if self.generation == 2:
            symbols.append(
                {
                    "symbol": "NEWUSDT",
                    "status": "TRADING",
                    "baseAsset": "NEW",
                    "quoteAsset": "USDT",
                    "contractType": "PERPETUAL",
                }
            )
        return {"symbols": symbols}


@pytest.mark.asyncio
async def test_universe_filters_and_detects_new_listing():
    rest = FakeRest()
    manager = MarketUniverseManager(rest, ["USDT"])
    await manager.refresh(("spot", "futures"))
    assert {(x.market_type, x.symbol) for x in manager.active()} == {
        ("spot", "BTCUSDT"),
        ("futures", "BTCUSDT"),
    }
    rest.generation = 2
    await manager.refresh(("spot", "futures"))
    assert ("spot", "NEWUSDT") in manager.added
    assert ("futures", "NEWUSDT") in manager.added


def test_ranking_liquidity_floor_and_pinned_hysteresis():
    selector = DynamicSymbolSelector(["BTCUSDT"], min_volume=1_000_000, residence_seconds=300)
    rows = [
        {
            "market_type": "spot",
            "symbol": "BTCUSDT",
            "quote_volume": 50_000_000,
            "price_change_pct": 2,
            "spread_bps": 1,
            "trade_count_24h": 1000,
        },
        {
            "market_type": "spot",
            "symbol": "TINYUSDT",
            "quote_volume": 100,
            "price_change_pct": 500,
            "spread_bps": 50,
            "trade_count_24h": 2,
        },
        {
            "market_type": "spot",
            "symbol": "ETHUSDT",
            "quote_volume": 40_000_000,
            "price_change_pct": 3,
            "spread_bps": 1,
            "trade_count_24h": 900,
        },
    ]
    ranked = selector.rank(rows, "spot")
    assert ranked[0]["symbol"] != "TINYUSDT"
    selected = selector.select(ranked, "spot", 1)
    assert "BTCUSDT" in selected
    selector.promoted_at[("spot", "BTCUSDT")] = datetime.now(UTC) - timedelta(seconds=10)
    assert "BTCUSDT" in selector.select([], "spot", 1)


def test_advanced_tier_does_not_churn_on_each_ranking_refresh():
    selector = DynamicSymbolSelector([], min_volume=0, residence_seconds=300)
    initial = [{"symbol": f"S{i}USDT"} for i in range(30)]
    selected = selector.select_advanced(initial, "spot", 20)
    shifted = initial[20:23] + initial[:20] + initial[23:]
    refreshed = selector.select_advanced(shifted, "spot", 20)
    assert refreshed == selected
    assert len(refreshed) == 20
