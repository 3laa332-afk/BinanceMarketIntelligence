from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from datetime import UTC, datetime
from typing import Any

import httpx

SPOT_REST = "https://api.binance.com"
FUTURES_REST = "https://fapi.binance.com"


class PublicRestClient:
    """Read-only client: this class exposes no authenticated or mutating method."""

    def __init__(self, timeout: float = 10, max_per_minute: int = 200) -> None:
        self.client = httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "BMI/0.1"})
        self.calls: deque[float] = deque()
        self.max_per_minute = max_per_minute
        self.ok = False
        self.errors = 0
        self.last_error: str | None = None
        self.last_attempt: datetime | None = None

    @staticmethod
    def _error_chain(exc: BaseException) -> str:
        parts = []
        current: BaseException | None = exc
        while current is not None and len(parts) < 6:
            detail = str(current) or repr(current)
            winerror = getattr(current, "winerror", None)
            if winerror is not None:
                detail = f"{detail} (winerror={winerror})"
            parts.append(f"{type(current).__name__}: {detail}")
            current = current.__cause__
        return " <- ".join(parts)

    async def close(self) -> None:
        await self.client.aclose()

    async def _get(self, base: str, path: str, params: dict[str, Any] | None = None) -> Any:
        now = time.monotonic()
        while self.calls and self.calls[0] < now - 60:
            self.calls.popleft()
        if len(self.calls) >= self.max_per_minute:
            await asyncio.sleep(max(0, 60 - (now - self.calls[0])))
        for attempt in range(4):
            self.last_attempt = datetime.now(UTC)
            try:
                response = await self.client.get(base + path, params=params)
                if response.status_code in (418, 429):
                    delay = float(response.headers.get("Retry-After", 2**attempt))
                    await asyncio.sleep(delay + random.random())
                    continue
                response.raise_for_status()
                self.calls.append(time.monotonic())
                self.ok = True
                self.last_error = None
                return response.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                self.errors += 1
                self.ok = False
                self.last_error = self._error_chain(exc)
                if attempt == 3:
                    raise
                await asyncio.sleep(2**attempt + random.random())
        raise RuntimeError("Binance REST retry budget exhausted")

    async def exchange_info(self, market_type: str) -> dict[str, Any]:
        if market_type == "spot":
            return await self._get(SPOT_REST, "/api/v3/exchangeInfo")
        return await self._get(FUTURES_REST, "/fapi/v1/exchangeInfo")

    async def ticker_24h(self, market_type: str) -> list[dict[str, Any]]:
        path = "/api/v3/ticker/24hr" if market_type == "spot" else "/fapi/v1/ticker/24hr"
        return await self._get(SPOT_REST if market_type == "spot" else FUTURES_REST, path)

    async def book_tickers(self, market_type: str) -> list[dict[str, Any]]:
        path = (
            "/api/v3/ticker/bookTicker" if market_type == "spot" else "/fapi/v1/ticker/bookTicker"
        )
        return await self._get(SPOT_REST if market_type == "spot" else FUTURES_REST, path)

    async def mark_prices(self) -> list[dict[str, Any]]:
        return await self._get(FUTURES_REST, "/fapi/v1/premiumIndex")

    async def open_interest(self, symbol: str) -> dict[str, Any]:
        return await self._get(FUTURES_REST, "/fapi/v1/openInterest", {"symbol": symbol})

    async def funding_rate(self, symbol: str, limit: int = 1) -> list[dict[str, Any]]:
        return await self._get(
            FUTURES_REST, "/fapi/v1/fundingRate", {"symbol": symbol, "limit": limit}
        )

    async def depth(self, symbol: str, market_type: str, limit: int = 100) -> dict[str, Any]:
        base = SPOT_REST if market_type == "spot" else FUTURES_REST
        path = "/api/v3/depth" if market_type == "spot" else "/fapi/v1/depth"
        return await self._get(base, path, {"symbol": symbol, "limit": limit})

    async def klines(
        self, symbol: str, market_type: str, interval: str, limit: int = 300,
        start_time: int | None = None, end_time: int | None = None,
    ) -> list[list[Any]]:
        """Fetch public historical candles through the shared Binance REST client."""
        if market_type not in {"spot", "futures"}:
            raise ValueError("market_type_invalid")
        if interval not in {"15m", "1h", "4h", "1d", "1w"}:
            raise ValueError("interval_invalid")
        if not symbol.isascii() or not symbol.isalnum() or not 1 <= len(symbol) <= 20:
            raise ValueError("symbol_invalid")
        if not 210 <= limit <= 500:
            raise ValueError("kline_limit_invalid")
        base, path = (
            (SPOT_REST, "/api/v3/klines")
            if market_type == "spot"
            else (FUTURES_REST, "/fapi/v1/klines")
        )
        params = {"symbol": symbol.upper(), "interval": interval, "limit": limit}
        if start_time is not None:
            params["startTime"] = int(start_time)
        if end_time is not None:
            params["endTime"] = int(end_time)
        if start_time is not None and end_time is not None and start_time >= end_time:
            raise ValueError("kline_time_range_invalid")
        return await self._get(base, path, params)
