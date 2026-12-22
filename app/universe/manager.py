from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from app.collectors.rest_client import PublicRestClient


@dataclass
class UniverseSymbol:
    market_type: str
    symbol: str
    status: str
    base_asset: str
    quote_asset: str
    discovered_at: datetime
    active: bool = True

    def as_dict(self) -> dict:
        return {**asdict(self), "discovered_at": self.discovered_at.isoformat()}


class MarketUniverseManager:
    def __init__(self, rest: PublicRestClient, quote_assets: list[str]) -> None:
        self.rest = rest
        self.quote_assets = set(quote_assets)
        self.symbols: dict[tuple[str, str], UniverseSymbol] = {}
        self.last_refresh: datetime | None = None
        self.added: set[tuple[str, str]] = set()
        self.removed: set[tuple[str, str]] = set()

    async def refresh(self, markets: tuple[str, ...] = ("spot", "futures")) -> None:
        now = datetime.now(UTC)
        seen: set[tuple[str, str]] = set()
        active_before = {key for key, item in self.symbols.items() if item.active}
        for market in markets:
            payload = await self.rest.exchange_info(market)
            for raw in payload.get("symbols", []):
                quote = str(raw.get("quoteAsset", "")).upper()
                status = str(raw.get("status", ""))
                contract_type = raw.get("contractType")
                eligible = (
                    quote in self.quote_assets
                    and status == "TRADING"
                    and (market == "spot" or contract_type == "PERPETUAL")
                )
                if not eligible:
                    continue
                symbol = str(raw["symbol"]).upper()
                key = (market, symbol)
                seen.add(key)
                if key not in self.symbols:
                    self.symbols[key] = UniverseSymbol(
                        market_type=market,
                        symbol=symbol,
                        status=status,
                        base_asset=str(raw.get("baseAsset", "")),
                        quote_asset=quote,
                        discovered_at=now,
                    )
        self.added = seen - active_before
        self.removed = active_before - seen
        for key, item in self.symbols.items():
            item.active = key in seen
        self.last_refresh = now

    def active(self, market_type: str | None = None) -> list[UniverseSymbol]:
        return [
            item
            for item in self.symbols.values()
            if item.active and (market_type is None or item.market_type == market_type)
        ]

    def stats(self) -> dict:
        return {
            "spot": len(self.active("spot")),
            "futures": len(self.active("futures")),
            "total": len(self.active()),
            "added_last_refresh": len(self.added),
            "removed_last_refresh": len(self.removed),
            "last_refresh": self.last_refresh.isoformat() if self.last_refresh else None,
        }
