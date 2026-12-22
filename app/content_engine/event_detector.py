from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

from app.content_engine.config import ContentEngineConfig
from app.content_engine.models import EventType

ARABIC_DESCRIPTIONS = {
    EventType.BREAKOUT_ATTEMPT: "تحرك السعر قرب منطقة فنية مهمة مع اتساع ملموس في النشاط.",
    EventType.FAILED_BREAKOUT: "تحرك السعر خارج منطقة فنية ثم عاد داخلها خلال نافذة قصيرة مع ضعف التأكيدات.",
    EventType.LIQUIDATION_BURST: "ارتفاع غير معتاد في عدد أو قيمة التصفيات مقارنة بخط الأساس خلال نافذة قصيرة.",
    EventType.OPEN_INTEREST_EXPANSION: "ارتفاع ملحوظ في الفائدة المفتوحة مقارنة بخط الأساس.",
    EventType.OPEN_INTEREST_FLUSH: "انخفاض قوي في الفائدة المفتوحة مصاحب لحركة سعرية واضحة.",
    EventType.SPOT_FUTURES_DIVERGENCE: "اختلاف ملحوظ بين نشاط السوق الفوري والعقود.",
    EventType.BASIS_ANOMALY: "اتساع أو انكماش غير معتاد في الفارق بين العقود والسوق الفوري.",
    EventType.LEAD_LAG_SHIFT: "تغير مستقر في السوق الذي سبق الحركة خلال النوافذ المرصودة.",
    EventType.ORDER_BOOK_WALL: "ظهور كتلة سيولة مهمة وقريبة من السعر في دفتر الأوامر.",
    EventType.LIQUIDITY_VACUUM: "ظهور منطقة منخفضة السيولة بالقرب من السعر الحالي.",
    EventType.LARGE_TRADE_CLUSTER: "تجمع صفقات كبيرة خلال نافذة زمنية قصيرة.",
    EventType.CVD_PRICE_DIVERGENCE: "اختلاف مرصود بين مسار السعر ومسار التدفق التراكمي.",
    EventType.VOLUME_EXPANSION: "ارتفاع غير معتاد في حجم أو معدل التداول مقارنة بخط الأساس.",
    EventType.FUNDING_EXTREME: "وصول التمويل إلى مستوى شاذ مقارنة بخط الأساس المرصود.",
    EventType.MULTI_EVIDENCE_MARKET_EVENT: "حدث مركب تدعمه مجموعات أدلة مستقلة متعددة.",
}


class EventDetector:
    def __init__(self, config: ContentEngineConfig) -> None:
        self.config = config

    def candidates(self, snapshot: dict[str, Any], now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or datetime.now(UTC)
        symbol, market = snapshot["symbol"], snapshot.get("market", "combined")
        event_time = snapshot.get("event_time") or now
        metrics = snapshot.get("metrics", {})
        mapping = [
            (EventType.BREAKOUT_ATTEMPT, bool(metrics.get("breakout_attempt"))),
            (EventType.FAILED_BREAKOUT, bool(metrics.get("failed_breakout"))),
            (EventType.LIQUIDATION_BURST, abs(metrics.get("liquidation_z") or 0) >= 3),
            (EventType.OPEN_INTEREST_EXPANSION, (metrics.get("oi_change_pct") or 0) >= 2),
            (EventType.OPEN_INTEREST_FLUSH, (metrics.get("oi_change_pct") or 0) <= -2),
            (EventType.BASIS_ANOMALY, abs(metrics.get("basis_z") or 0) >= 3),
            (EventType.FUNDING_EXTREME, abs(metrics.get("funding_z") or 0) >= 3),
            (EventType.ORDER_BOOK_WALL, (metrics.get("wall_strength") or 0) >= 3),
            (EventType.LIQUIDITY_VACUUM, (metrics.get("vacuum_score") or 0) >= 70),
            (EventType.LARGE_TRADE_CLUSTER, (metrics.get("large_trade_count") or 0) >= 3),
            (EventType.VOLUME_EXPANSION, (metrics.get("volume_z") or 0) >= 3),
            (EventType.CVD_PRICE_DIVERGENCE, bool(metrics.get("cvd_divergence"))),
            (EventType.SPOT_FUTURES_DIVERGENCE, (metrics.get("cross_evidence") or 0) >= 70),
            (EventType.LEAD_LAG_SHIFT, (metrics.get("lead_lag_evidence") or 0) >= 70),
            (EventType.MULTI_EVIDENCE_MARKET_EVENT, (metrics.get("independent_signal_groups") or 0) >= 3),
        ]
        output = []
        for event_type, active in mapping:
            if not active:
                continue
            raw = f"{symbol}:{market}:{event_type}:{int(event_time.timestamp() // 10)}:{self.config.calculation_version}"
            facts = list(snapshot.get("facts", []))
            if event_type == EventType.VOLUME_EXPANSION and metrics.get("volume_z") is not None:
                facts.append({
                    "type": "volume_zscore",
                    "source_group": "trade_flow",
                    "source_module": "trade_flow",
                    "source_market": market,
                    "source_event_time": event_time,
                    "value": metrics["volume_z"],
                    "contribution": 20,
                    "direction": snapshot.get("direction", "unknown"),
                    "unit": "degree_z",
                    "explanation": "قيمة شذوذ حجم التداول مقارنة بخط الأساس.",
                })
            output.append({"event_id": sha256(raw.encode()).hexdigest()[:32], "symbol": symbol, "market": market,
                           "event_type": event_type, "event_time": event_time, "window_start": event_time - timedelta(minutes=5),
                           "window_end": event_time, "direction": snapshot.get("direction", "unknown"),
                           "title_hint": f"{event_type.value} — {symbol}", "summary_hint": ARABIC_DESCRIPTIONS[event_type],
                           "facts": facts, "metadata": {
                               "price": metrics.get("price"),
                               "volume_zscore": metrics.get("volume_z"),
                               "volume_usdt": metrics.get("volume_usdt"),
                               "wall_strength_zscore": metrics.get("wall_strength"),
                               "depth_imbalance": metrics.get("depth_imbalance"),
                               "liquidity_data_live": metrics.get("liquidity_data_live") is True,
                           }})
        return output
