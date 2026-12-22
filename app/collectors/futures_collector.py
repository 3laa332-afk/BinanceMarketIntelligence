def futures_market_streams(symbols: list[str]) -> list[str]:
    streams: list[str] = []
    for symbol in symbols:
        key = symbol.lower()
        streams.extend(
            [
                f"{key}@aggTrade",
                f"{key}@kline_1m",
                f"{key}@markPrice@1s",
                f"{key}@forceOrder",
            ]
        )
    return streams


def futures_public_streams(symbols: list[str]) -> list[str]:
    return [f"{symbol.lower()}@bookTicker" for symbol in symbols]


def futures_depth_streams(symbols: list[str]) -> list[str]:
    return [f"{symbol.lower()}@depth@500ms" for symbol in symbols]


def futures_streams(symbols: list[str]) -> list[str]:
    """All requested streams; callers must split market/public endpoints."""
    return futures_market_streams(symbols) + futures_public_streams(symbols)
