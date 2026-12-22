from __future__ import annotations

import math
from datetime import UTC, datetime


class DynamicSymbolSelector:
    def __init__(self, pinned: list[str], min_volume: float, residence_seconds: int) -> None:
        self.pinned = set(pinned)
        self.min_volume = min_volume
        self.residence_seconds = residence_seconds
        self.promoted_at: dict[tuple[str, str], datetime] = {}
        self.current_deep: dict[str, set[str]] = {"spot": set(), "futures": set()}
        self.advanced_promoted_at: dict[tuple[str, str], datetime] = {}
        self.current_advanced: dict[str, set[str]] = {"spot": set(), "futures": set()}

    def rank(self, rows: list[dict], market_type: str) -> list[dict]:
        ranked = []
        for row in rows:
            volume = max(0.0, float(row.get("quote_volume", 0) or 0))
            change = abs(float(row.get("price_change_pct", 0) or 0))
            spread = max(0.0, float(row.get("spread_bps", 0) or 0))
            trades = max(0.0, float(row.get("trade_count_24h", 0) or 0))
            liquid = volume >= self.min_volume
            score = (
                min(55, math.log10(max(volume, 1)) * 6)
                + min(20, math.log10(max(trades, 1)) * 4)
                + min(15, change)
                + max(0, 10 - min(spread, 10))
            )
            if not liquid:
                score *= 0.25
            reasons = [f"quote_volume={volume:.0f}", f"24h_change={change:.2f}%"]
            if spread:
                reasons.append(f"spread={spread:.2f}bps")
            ranked.append(
                {**row, "monitoring_score": round(score, 3), "selection_reasons": reasons}
            )
        ranked.sort(key=lambda item: item["monitoring_score"], reverse=True)
        for rank, row in enumerate(ranked, 1):
            row["rank"] = rank
        return ranked

    def select(self, ranked: list[dict], market_type: str, maximum: int) -> set[str]:
        now = datetime.now(UTC)
        eligible = [
            row["symbol"] for row in ranked if row.get("quote_volume", 0) >= self.min_volume
        ]
        target = set(eligible[:maximum]) | {
            s for s in self.pinned if any(r["symbol"] == s for r in ranked)
        }
        current = self.current_deep[market_type]
        protected = {
            symbol
            for symbol in current
            if (now - self.promoted_at.get((market_type, symbol), now)).total_seconds()
            < self.residence_seconds
        }
        target |= protected
        for symbol in target - current:
            self.promoted_at[(market_type, symbol)] = now
        self.current_deep[market_type] = target
        return target

    def select_advanced(self, ranked: list[dict], market_type: str, maximum: int) -> set[str]:
        if maximum <= 0:
            self.current_advanced[market_type] = set()
            return set()
        now = datetime.now(UTC)
        ordered = [row["symbol"] for row in ranked]
        ranks = {symbol: index for index, symbol in enumerate(ordered, 1)}
        current = self.current_advanced[market_type]
        keep = {symbol for symbol in current if symbol in ranks}
        selected = set(keep)
        for symbol in ordered:
            if len(selected) >= maximum:
                break
            selected.add(symbol)
        for symbol in selected - current:
            self.advanced_promoted_at[(market_type, symbol)] = now
        self.current_advanced[market_type] = selected
        return selected
