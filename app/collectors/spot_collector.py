def spot_streams(symbols: list[str]) -> list[str]:
    streams: list[str] = []
    for symbol in symbols:
        key = symbol.lower()
        streams.extend([f"{key}@aggTrade", f"{key}@bookTicker", f"{key}@kline_1m"])
    return streams


def spot_deep_streams(symbols: list[str]) -> list[str]:
    streams: list[str] = []
    for symbol in symbols:
        key = symbol.lower()
        streams.extend([f"{key}@aggTrade", f"{key}@kline_1m"])
    return streams


def spot_depth_streams(symbols: list[str]) -> list[str]:
    return [f"{symbol.lower()}@depth" for symbol in symbols]
