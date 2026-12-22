from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.alerts.telegram_notifier import TelegramNotifier
from app.models.market import MarketEvent
from app.storage.database import Database


class AlertManager:
    def __init__(
        self,
        database: Database,
        notifier: TelegramNotifier,
        min_confidence: float = 70,
        cooldown_seconds: int = 300,
    ) -> None:
        self.database, self.notifier = database, notifier
        self.min_confidence, self.cooldown_seconds = min_confidence, cooldown_seconds
        self.last_sent: dict[str, datetime] = {}
        self.last_suppressed_persisted: dict[str, datetime] = {}
        self.suppressed: dict[str, int] = {}

    async def publish(self, event: MarketEvent, data_fresh: bool = True) -> bool:
        key = f"{event.market_type}:{event.symbol}:{event.event_type}"
        now = datetime.now(UTC)
        reason = ""
        if not data_fresh:
            reason = "stale_or_incomplete_data"
        elif event.confidence < self.min_confidence:
            reason = "below_minimum_confidence"
        elif key in self.last_sent and now - self.last_sent[key] < timedelta(
            seconds=self.cooldown_seconds
        ):
            reason = "cooldown_deduplication"
        payload = event.model_dump(mode="json")
        payload["suppressed_reason"] = reason or None
        if reason:
            self.suppressed[reason] = self.suppressed.get(reason, 0) + 1
            last_persisted = self.last_suppressed_persisted.get(key)
            if (
                last_persisted is None
                or now - last_persisted >= timedelta(seconds=self.cooldown_seconds)
            ):
                await self.database.save_alert(key, payload)
                self.last_suppressed_persisted[key] = now
            if len(self.last_suppressed_persisted) > 10_000:
                cutoff = now - timedelta(seconds=self.cooldown_seconds)
                self.last_suppressed_persisted = {
                    item_key: persisted_at
                    for item_key, persisted_at in self.last_suppressed_persisted.items()
                    if persisted_at >= cutoff
                }
            return False
        await self.database.save_alert(key, payload)
        self.last_sent[key] = now
        evidence = "\n".join(
            f"• {self._evidence_label(key)}: {self._format_evidence(key, value)}"
            for key, value in event.evidence.items()
        )
        text = (
            f"🚨 تنبيه سوق — {event.symbol}\nالحالة: {event.title}\n"
            f"الأدلة:\n{evidence}\nالثقة: {event.confidence:.0f}/100\n"
            f"الوقت: {event.event_time.isoformat()}"
        )
        return await self.notifier.send(text)

    @staticmethod
    def _evidence_label(key: str) -> str:
        return {
            "price": "السعر",
            "largest_trade": "أكبر صفقة مرصودة",
            "delta": "صافي ضغط الشراء والبيع",
            "cvd": "التدفق التراكمي",
            "volume_zscore": "مقياس قفزة الحجم",
            "wall_strength": "قوة الجدار",
            "wall_distance": "بعد الجدار",
            "vacuum_score": "مؤشر فراغ السيولة",
            "orderbook_imbalance": "اختلال دفتر الأوامر",
            "depth_imbalance": "اختلال عمق السوق",
            "bid_ask_ratio": "نسبة الطلب إلى العرض",
            "spread_bps": "فارق السعر",
            "BTC.D": "هيمنة البيتكوين",
            "USDT.D": "هيمنة التيثر",
            "market_cap_change_24h_pct": "تغير القيمة السوقية خلال 24 ساعة",
            "current_percent": "القراءة الحالية",
            "previous_percent": "القراءة السابقة",
            "crossed_level_percent": "المستوى المعبر",
            "market_liquidity_regime": "حالة السيولة",
            "regime_summary": "دلالة السيولة",
            "scalping_filter": "فلتر المضاربة",
            "risk_framework": "إطار المخاطر العام",
            "dominance_status": "حالة قراءة الهيمنة",
        }.get(key, key.replace("_", " "))

    @staticmethod
    def _format_evidence(key: str, value) -> str:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if key in {"price", "largest_trade", "delta", "cvd"}:
                absolute = abs(value)
                sign = "+" if key in {"delta", "cvd"} and value > 0 else ""
                if absolute >= 1_000_000:
                    return f"{sign}{value / 1_000_000:,.2f} مليون USDT"
                if absolute >= 10_000:
                    return f"{sign}{value / 1_000:,.1f} ألف USDT"
                return f"{sign}{value:,.2f} USDT"
            if key in {"volume_zscore", "wall_strength"}:
                return f"{value:+.2f} درجة Z"
            if key == "vacuum_score":
                return f"{value:.2f} نقطة مؤشر"
            if key in {"orderbook_imbalance", "depth_imbalance", "bid_ask_ratio"}:
                return f"{value:+.3f} نسبة بلا وحدة"
            if key == "spread_bps":
                return f"{value:,.1f} نقطة أساس"
            if key in {
                "BTC.D",
                "USDT.D",
                "current_percent",
                "previous_percent",
                "crossed_level_percent",
                "wall_distance",
            }:
                return f"{value:.2f}%"
            if key == "market_cap_change_24h_pct":
                return f"{value:+.2f}%"
        return str(value)
