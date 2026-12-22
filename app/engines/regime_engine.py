def detect_regime(price_change_pct: float, volume_zscore: float, spread_bps: float) -> str:
    if spread_bps > 20:
        return "illiquid"
    if abs(price_change_pct) < 0.15 and abs(volume_zscore) < 1:
        return "range"
    if volume_zscore > 2 and abs(price_change_pct) > 0.5:
        return "volatile_trend_up" if price_change_pct > 0 else "volatile_trend_down"
    return "trend_up" if price_change_pct > 0 else "trend_down"
