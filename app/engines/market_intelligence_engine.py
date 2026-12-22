from __future__ import annotations

from datetime import UTC, datetime

from app.models.market import IntelligenceSignal


def compose_signal(
    symbol: str,
    market_type: str,
    flow_delta: float,
    volume_zscore: float,
    imbalance: float,
    regime: str,
    fresh: bool,
) -> IntelligenceSignal:
    flow = max(
        -100, min(100, flow_delta / max(abs(flow_delta), 1) * min(abs(flow_delta) ** 0.5, 100))
    )
    volume = max(-100, min(100, volume_zscore * 20))
    liquidity = max(-100, min(100, imbalance * 100))
    components = {"trade_flow": flow, "volume_anomaly": volume, "liquidity": liquidity}
    weights = {"trade_flow": 0.45, "volume_anomaly": 0.25, "liquidity": 0.30}
    directional = sum(components[k] * weights[k] for k in weights)
    score = 50 + directional / 2
    confidence = min(100, 45 + abs(directional) / 2 + (10 if fresh else -30))
    now = datetime.now(UTC)
    return IntelligenceSignal(
        market_type=market_type,
        symbol=symbol,
        event_time=now,
        source="market_intelligence_engine",
        score=score,
        confidence=max(0, confidence),
        regime=regime,
        risk_level="high" if abs(directional) > 65 else "medium",
        summary="ضغط شراء"
        if directional > 15
        else ("ضغط بيع" if directional < -15 else "توازن نسبي"),
        components=components,
        supporting_evidence=[
            f"{k}={v:.1f} (weight={weights[k]:.2f})"
            for k, v in components.items()
            if v * directional > 0
        ],
        opposing_evidence=[
            f"{k}={v:.1f} (weight={weights[k]:.2f})"
            for k, v in components.items()
            if v * directional < 0
        ],
        bullish_scenario="استمرار دلتا موجبة وتحسن اختلال السيولة",
        bearish_scenario="تحول الدلتا للسالب وتراجع سيولة الشراء",
        data_fresh=fresh,
    )
