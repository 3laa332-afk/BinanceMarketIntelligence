from __future__ import annotations

import hashlib
import re
import unicodedata
from difflib import SequenceMatcher
from typing import ClassVar

from app.content_engine.models import SQUARE_GROWTH_EVENT_TYPES, MarketContentEvent

from .engine import EXTERNAL_LINK_PATTERN, EXTERNAL_PROMOTION_TERMS, FORBIDDEN, display
from .models import (
    ContentStrategy,
    DraftLength,
    EditorialClosing,
    EditorialContext,
    EditorialEvidence,
    EditorialOpening,
    PostFormat,
    WritingStyle,
)

EDITORIAL_VERSION = "4.0.0"
MAX_FULL_SIMILARITY = 0.68
MAX_OPENING_SIMILARITY = 0.60
MAX_CLOSING_SIMILARITY = 0.60
CLOSING_SOFT_PENALTY = 0.80
CLOSING_REBUILD_THRESHOLD = 0.92

EVENT_LABELS = {
    "TREND_MARKET_READING": "قراءة حالية لعملة رائجة تجمع حركة السعر مع التدفق والسيولة أو المشتقات",
    "BASIS_ANOMALY": "تحرك غير معتاد في الفارق بين السوق الفوري والعقود",
    "LEAD_LAG_SHIFT": "تغير الطرف الذي يقود الحركة بين السوقين",
    "OPEN_INTEREST_EXPANSION": "زيادة واضحة في العقود المفتوحة",
    "OPEN_INTEREST_FLUSH": "خروج سريع من العقود المفتوحة",
    "FUNDING_EXTREME": "معدل تمويل عند مستوى غير معتاد",
    "LIQUIDATION_BURST": "موجة تصفيات قوية",
    "FAILED_BREAKOUT": "محاولة اختراق لم تستطع الثبات",
    "BREAKOUT_ATTEMPT": "محاولة لاختبار منطقة سعرية مهمة",
    "LIQUIDITY_VACUUM": "منطقة سيولة منخفضة قريبة من السعر",
    "ORDER_BOOK_WALL": "جدار سيولة مؤثر قرب السعر",
    "LARGE_TRADE_CLUSTER": "نشاط لافت للصفقات الكبيرة",
    "CVD_PRICE_DIVERGENCE": "اختلاف بين حركة السعر وتدفق التداول",
    "VOLUME_EXPANSION": "توسع غير معتاد في نشاط التداول",
    "DOMINANCE_LEVEL_BREAK": "عبور مستوى محدد في هيمنة البيتكوين أو التيثر",
    "SPOT_FUTURES_DIVERGENCE": "اختلاف واضح بين السوق الفوري والعقود",
    "MULTI_EVIDENCE_MARKET_EVENT": "حركة تدعمها عدة مؤشرات مستقلة",
    "CHART_TECHNICAL_ANALYSIS": "قراءة فنية للشارت مبنية على شموع مغلقة ومؤشرات محسوبة",
}

FACT_LABELS = {
    "price": "السعر",
    "price_change_24h": "تغير السعر خلال يوم",
    "quote_volume_24h": "حجم التداول خلال يوم",
    "volume": "قيمة التداول المرصودة",
    "volume_zscore": "شذوذ حجم التداول",
    "trade_rate": "معدل تنفيذ الصفقات (صفقة/ث)",
    "delta": "صافي ضغط الشراء والبيع",
    "cvd": "صافي التدفق التراكمي",
    "buy_volume": "حجم الشراء",
    "sell_volume": "حجم البيع",
    "open_interest": "كمية العقود المفتوحة (وحدة الأصل)",
    "open_interest_change": "تغير قيمة العقود المفتوحة",
    "funding": "معدل التمويل",
    "liquidations": "قيمة التصفيات (USDT)",
    "liquidation_count": "عدد التصفيات",
    "basis": "الفارق بين الفوري والعقود",
    "lead_lag": "مؤشر تغير قيادة الحركة",
    "spot_confirmation": "تأكيد السوق الفوري",
    "futures_confirmation": "تأكيد سوق العقود",
    "orderbook_imbalance": "اختلال دفتر الأوامر",
    "depth_imbalance": "اختلال عمق السوق",
    "bid_ask_ratio": "نسبة الطلب إلى العرض",
    "wall_strength": "قوة جدار السيولة",
    "wall_distance": "بعد جدار السيولة",
    "vacuum_score": "مؤشر فراغ السيولة",
    "large_trade_count": "عدد الصفقات الكبيرة المرصودة",
    "large_trade_notional": "قيمة نشاط المحافظ الكبيرة (USDT)",
    "large_trade_buy_notional": "قيمة شراء المحافظ الكبيرة (USDT)",
    "large_trade_sell_notional": "قيمة بيع المحافظ الكبيرة (USDT)",
    "spread": "فارق أفضل سعر شراء وبيع",
    "dominance": "هيمنة السوق",
    "crossed_level": "مستوى الهيمنة المكسور",
    "previous_dominance": "قراءة الهيمنة السابقة",
    "slippage": "الانزلاق المقدر",
    "ema20": "المتوسط الأسي EMA 20",
    "ema50": "المتوسط الأسي EMA 50",
    "ema200": "المتوسط الأسي EMA 200",
    "rsi14": "مؤشر القوة النسبية RSI 14",
    "macd_histogram": "فرق MACD عن خط الإشارة",
    "atr14": "متوسط المدى الحقيقي ATR 14",
    "volume_ratio_20": "حجم التداول مقارنة بمتوسط 20 شمعة",
    "support": "أقرب دعم مرصود",
    "resistance": "أقرب مقاومة مرصودة",
}

EVENT_EVIDENCE_PRIORITY = {
    "TREND_MARKET_READING": ["price_change_24h", "quote_volume_24h", "price", "delta", "open_interest_change", "funding", "liquidations", "large_trade_notional", "spread", "orderbook_imbalance", "depth_imbalance", "basis"],
    "BASIS_ANOMALY": ["basis", "spot_confirmation", "futures_confirmation", "price", "open_interest", "funding", "lead_lag"],
    "LEAD_LAG_SHIFT": ["lead_lag", "spot_confirmation", "futures_confirmation", "basis", "delta", "price"],
    "LIQUIDATION_BURST": ["liquidations", "liquidation_count", "open_interest_change", "price", "delta", "spot_confirmation"],
    "ORDER_BOOK_WALL": ["wall_strength", "depth_imbalance", "volume", "wall_distance", "orderbook_imbalance", "spread", "price"],
    "LIQUIDITY_VACUUM": ["vacuum_score", "depth_imbalance", "spread", "slippage", "wall_distance", "price"],
    "OPEN_INTEREST_EXPANSION": ["open_interest_change", "open_interest", "funding", "price", "delta"],
    "OPEN_INTEREST_FLUSH": ["open_interest_change", "open_interest", "liquidations", "price", "delta"],
    "FUNDING_EXTREME": ["funding", "open_interest", "basis", "price", "spot_confirmation"],
    "FAILED_BREAKOUT": ["price", "volume", "delta", "cvd", "spot_confirmation", "orderbook_imbalance"],
    "BREAKOUT_ATTEMPT": ["price", "volume", "trade_rate", "delta", "spot_confirmation", "wall_strength"],
    "LARGE_TRADE_CLUSTER": ["large_trade_count", "large_trade_notional", "large_trade_buy_notional", "large_trade_sell_notional", "delta", "price", "orderbook_imbalance"],
    "CVD_PRICE_DIVERGENCE": ["cvd", "price", "delta", "buy_volume", "sell_volume", "spot_confirmation"],
    "VOLUME_EXPANSION": ["volume_zscore", "volume", "trade_rate", "delta", "large_trade_count", "price"],
    "DOMINANCE_LEVEL_BREAK": ["dominance", "crossed_level", "previous_dominance"],
    "SPOT_FUTURES_DIVERGENCE": ["spot_confirmation", "futures_confirmation", "basis", "delta", "price"],
    "CHART_TECHNICAL_ANALYSIS": ["price", "ema20", "ema50", "ema200", "rsi14", "macd_histogram", "volume_ratio_20", "support", "resistance", "atr14"],
}

CORE_EVIDENCE_BY_EVENT = {
    "ORDER_BOOK_WALL": ("wall_strength", "depth_imbalance", "volume"),
    "VOLUME_EXPANSION": ("volume_zscore", "volume"),
    "DOMINANCE_LEVEL_BREAK": ("dominance", "crossed_level"),
    "CHART_TECHNICAL_ANALYSIS": ("price", "ema20", "rsi14"),
}

ANGLES = {
    "TREND_MARKET_READING": "قراءة مشروطة لعملة رائجة من السعر والتدفق والسيولة والمراكز",
    "BASIS_ANOMALY": "تغير غير معتاد في الفارق بين الفوري والعقود",
    "LEAD_LAG_SHIFT": "تغير الجهة التي تقود الحركة",
    "LIQUIDATION_BURST": "ضغط تصفيات يرفع حساسية الحركة",
    "ORDER_BOOK_WALL": "جدار سيولة يحد من امتداد الحركة",
    "LIQUIDITY_VACUUM": "سيولة منخفضة قد تسمح بحركة أسرع",
    "OPEN_INTEREST_EXPANSION": "تراكم مراكز يزيد حساسية السعر",
    "OPEN_INTEREST_FLUSH": "تفريغ سريع للمراكز المفتوحة",
    "FUNDING_EXTREME": "تمويل غير معتاد يحتاج مراقبة التوازن",
    "FAILED_BREAKOUT": "اختراق لم يحصل على التأكيد الكافي",
    "BREAKOUT_ATTEMPT": "اختبار مستوى مهم ما زال بحاجة إلى تأكيد",
    "LARGE_TRADE_CLUSTER": "نشاط صفقات كبيرة يغير إيقاع السوق",
    "CVD_PRICE_DIVERGENCE": "السعر وتدفق التداول لا يتحركان بالقصة نفسها",
    "VOLUME_EXPANSION": "نشاط تداول أعلى من المعتاد",
    "DOMINANCE_LEVEL_BREAK": "تغير في حصة BTC أو USDT من القيمة السوقية الإجمالية",
    "SPOT_FUTURES_DIVERGENCE": "العقود تتحرك دون تأكيد مماثل من الفوري",
    "MULTI_EVIDENCE_MARKET_EVENT": "عدة مؤشرات تلتقي حول حركة واحدة",
    "CHART_TECHNICAL_ANALYSIS": "قراءة فنية مشروطة من شموع Binance المغلقة، مع فصل الاتجاه عن الإشارة المؤكدة",
}

MOJIBAKE = ("Ã", "Â", "Ø", "Ù", "�")
FORBIDDEN_EDITORIAL = (
    "رصد المحرك", "اكتشف النظام", "الخوارزمية", "النموذج", "الذكاء الاصطناعي",
    "الأدلة متماسكة نسبيًا", "ما الذي ظهر في الأدلة؟",
    "السوق يرسل إشارات لكنه لا يوقّع ضمانات",
)

EVENT_CONCEPTS = {
    "BASIS_ANOMALY": ("الفارق بين السوقين", "اختلاف التسعير بين الفوري والعقود"),
    "LEAD_LAG_SHIFT": ("تبدل القيادة", "سبق أحد السوقين الآخر في الحركة المرصودة"),
    "LIQUIDATION_BURST": ("التصفيات", "إغلاق مراكز آلي أو قسري؛ ولا تحدد وحدها اتجاه الحركة التالية"),
    "OPEN_INTEREST_EXPANSION": ("المراكز المفتوحة", "قيمة العقود القائمة؛ ولا تكشف وحدها جهة أصحابها"),
    "OPEN_INTEREST_FLUSH": ("انكماش المراكز المفتوحة", "تراجع قيمة العقود القائمة خلال فترة الرصد"),
    "FUNDING_EXTREME": ("معدل التمويل", "دفعة دورية بين مراكز الشراء والبيع في العقود الدائمة"),
    "FAILED_BREAKOUT": ("محاولة الاختراق الفاشلة", "تجاوز مستوى ثم العودة إلى النطاق المرصود"),
    "BREAKOUT_ATTEMPT": ("محاولة الاختراق", "تجاوز نطاق يحتاج ثباتًا ومشاركة لتأكيده"),
    "LIQUIDITY_VACUUM": ("ضعف العمق", "قلة السيولة القريبة قد تزيد أثر الأوامر على السعر"),
    "ORDER_BOOK_WALL": ("كتلة الأوامر", "كمية معروضة في الدفتر قد تتغير قبل التنفيذ"),
    "LARGE_TRADE_CLUSTER": ("الصفقات الكبيرة", "حجم تداول لافت لا يكشف هوية المشاركين"),
    "CVD_PRICE_DIVERGENCE": ("اختلاف السعر والتدفق", "تنفيذ الصفقات لا يواكب حركة السعر بالطريقة نفسها"),
    "VOLUME_EXPANSION": ("زيادة الحجم", "مشاركة تداول أعلى لا تحدد الاتجاه بمفردها"),
    "DOMINANCE_LEVEL_BREAK": ("هيمنة السوق", "تغير حصة BTC أو USDT لا يحدد وحده اتجاه الأسعار"),
    "SPOT_FUTURES_DIVERGENCE": ("تباين السوقين", "حركة العقود لا يقابلها تأكيد مماثل من الفوري"),
    "TREND_MARKET_READING": ("قراءة الترند", "تجمع حركة السعر مع مؤشرات النشاط المتاحة"),
    "MULTI_EVIDENCE_MARKET_EVENT": ("تلاقي المؤشرات", "مصادر مستقلة تصف الحركة من زوايا مختلفة"),
}



class HumanNumberFormatter:
    @staticmethod
    def format(
        value: float | None,
        unit: str,
        fact_type: str,
        event_type: str | None = None,
    ) -> str:
        if value is None:
            return ""
        if event_type == "FUNDING_EXTREME":
            if fact_type == "funding":
                return f"{value:.4f}%"
            if fact_type in {"basis", "open_interest_change"}:
                return f"{value:.4f}%"
            if fact_type == "price":
                decimals = 2 if abs(value) >= 100 else 4
                return f"{value:,.{decimals}f} USDT"
        if fact_type in {"delta", "cvd"}:
            return HumanNumberFormatter._money(value, signed=True)
        if fact_type in {
            "quote_volume_24h", "volume", "buy_volume", "sell_volume",
            "large_trade_notional", "large_trade_buy_notional",
            "large_trade_sell_notional", "liquidations",
        }:
            return HumanNumberFormatter._money(value)
        absolute = abs(value)
        if fact_type == "price":
            decimals = (
                0 if absolute >= 1_000
                else 2 if absolute >= 1
                else 4 if absolute >= 0.01
                else 6
            )
            return f"{value:,.{decimals}f} USDT"
        return display(value, unit)

    @staticmethod
    def _money(value: float, signed: bool = False) -> str:
        """Format USDT amounts with a readable scale and explicit currency."""
        absolute = abs(value)
        sign = "+" if signed and value > 0 else ""
        if absolute >= 1_000_000_000:
            return f"{sign}{value / 1_000_000_000:,.2f} مليار USDT"
        if absolute >= 1_000_000:
            return f"{sign}{value / 1_000_000:,.2f} مليون USDT"
        if absolute >= 10_000:
            return f"{sign}{value / 1_000:,.1f} ألف USDT"
        return f"{sign}{value:,.2f} USDT"


class EditorialEvidenceSelector:
    def select(self, event: MarketContentEvent, minimum: int = 2, maximum: int = 4) -> tuple[list[EditorialEvidence], list[str]]:
        priority = EVENT_EVIDENCE_PRIORITY.get(event.event_type.value, ["price", "volume", "delta", "open_interest", "funding"])
        rank = {name: len(priority) - index for index, name in enumerate(priority)}
        candidates = []
        unavailable = []
        for item in event.evidence:
            if item.value is None or item.readiness_status != "ready" or item.freshness_status != "fresh" or item.relation == "unavailable":
                unavailable.append(item.evidence_type)
                continue
            if item.reliability_score < 50 or item.contribution_score <= 0:
                continue
            score = rank.get(item.evidence_type, 0) * 100 + item.contribution_score + item.reliability_score / 10
            candidates.append((score, item))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        selected = []
        core_types = CORE_EVIDENCE_BY_EVENT.get(event.event_type.value, ())
        for evidence_type in core_types:
            core = next(
                (item for _, item in candidates if item.evidence_type == evidence_type),
                None,
            )
            if core is not None and len(selected) < maximum:
                selected.append(self._convert(core, event.event_type.value))
        groups = {item.source_group for item in selected}
        for _, item in candidates:
            if len(selected) >= maximum:
                break
            if item.evidence_id in {entry.evidence_id for entry in selected}:
                continue
            if item.source_group in groups and len(groups) < minimum:
                continue
            selected.append(self._convert(item, event.event_type.value))
            groups.add(item.source_group)
        if len(selected) < minimum:
            for _, item in candidates:
                if len(selected) >= minimum:
                    break
                if item.evidence_id not in {entry.evidence_id for entry in selected}:
                    selected.append(self._convert(item, event.event_type.value))
        return selected, list(dict.fromkeys(unavailable))

    @staticmethod
    def _convert(item, event_type: str) -> EditorialEvidence:
        return EditorialEvidence(
            evidence_id=item.evidence_id,
            fact_type=item.evidence_type,
            display_name=FACT_LABELS.get(item.evidence_type, "مؤشر سوقي"),
            display_value=HumanNumberFormatter.format(
                item.value,
                item.unit,
                item.evidence_type,
                event_type,
            ),
            raw_value=item.value,
            unit=item.unit,
            source_group=item.source_group,
            source_time=item.source_event_time or item.observed_at,
            contribution_score=item.contribution_score,
            reliability_score=item.reliability_score,
            relation=item.relation,
            direction=item.direction,
        )


class HumorPlanner:
    def allowed(self, event: MarketContentEvent) -> bool:
        if event.event_type.value == "LIQUIDATION_BURST" and event.severity in {"high", "critical"}:
            return False
        if event.severity == "critical" or event.conflicting_evidence_count or event.data_completeness < 80:
            return False
        bucket = int(hashlib.sha256(event.event_id.encode()).hexdigest()[:8], 16) % 100
        return bucket < 30


class ContentStrategist:
    STYLE_BY_EVENT: ClassVar[dict[str, tuple[WritingStyle, ...]]] = {
        "TREND_MARKET_READING": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "BASIS_ANOMALY": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "LEAD_LAG_SHIFT": (WritingStyle.STORYTELLING, WritingStyle.PROFESSIONAL_ANALYTICAL),
        "LIQUIDATION_BURST": (WritingStyle.URGENT_BRIEF, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "FAILED_BREAKOUT": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "ORDER_BOOK_WALL": (WritingStyle.NEUTRAL_MARKET_UPDATE, WritingStyle.ENGAGING),
        "LIQUIDITY_VACUUM": (WritingStyle.ENGAGING, WritingStyle.PROFESSIONAL_ANALYTICAL),
        "LARGE_TRADE_CLUSTER": (WritingStyle.STORYTELLING, WritingStyle.ENGAGING),
        "FUNDING_EXTREME": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "OPEN_INTEREST_EXPANSION": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "OPEN_INTEREST_FLUSH": (WritingStyle.NEUTRAL_MARKET_UPDATE, WritingStyle.URGENT_BRIEF),
        "CVD_PRICE_DIVERGENCE": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
        "DOMINANCE_LEVEL_BREAK": (WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE),
    }

    def decide(self, event: MarketContentEvent, selected: list[EditorialEvidence], recent_angles: list[str]) -> ContentStrategy:
        angle = ANGLES.get(event.event_type.value, "ملخص سوق قصير لأهم حركة حالية")
        worthy = (
            event.status == "accepted"
            and event.freshness_status == "fresh"
            and len(selected) >= 2
            and any(item.relation in {"supports", "partial"} for item in selected)
            and event.event_score >= 75
            and event.confidence_score >= 75
            and self._has_trader_value(event, selected)
        )
        styles = self.STYLE_BY_EVENT.get(event.event_type.value, (WritingStyle.ENGAGING, WritingStyle.NEUTRAL_MARKET_UPDATE))
        index = int(hashlib.sha256(event.event_id.encode()).hexdigest()[-2:], 16) % len(styles)
        style = styles[index]
        humor = False
        if recent_angles.count(angle) >= 2:
            style = styles[(index + 1) % len(styles)]
        if style == WritingStyle.PROFESSIONAL_HUMOR and not humor:
            style = WritingStyle.PROFESSIONAL_ANALYTICAL
        return ContentStrategy(
            worthy=worthy,
            content_angle=angle,
            primary_insight=EVENT_LABELS.get(event.event_type.value, event.summary_hint),
            secondary_insight=self._secondary(selected),
            style=style,
            length=DraftLength.SHORT if style == WritingStyle.URGENT_BRIEF else DraftLength.MEDIUM,
            humor_allowed=humor,
            mention_conflict=bool(event.conflicting_evidence_count),
            reason="eligible_actionable_intelligence" if worthy else "insufficient_trader_value",
            post_format=self._choose_format(event, selected, recent_angles),
        )

    @staticmethod
    def _choose_format(
        event: MarketContentEvent,
        selected: list[EditorialEvidence],
        recent_angles: list[str],
    ) -> PostFormat:
        """Rotate useful editorial formats without changing the underlying facts."""
        if event.severity in {"high", "critical"} or event.event_type.value in {
            "LIQUIDATION_BURST", "FAILED_BREAKOUT", "BREAKOUT_ATTEMPT",
        }:
            return PostFormat.QUICK_BRIEF
        options = (
            PostFormat.ANALYSIS,
            PostFormat.QUESTION,
            PostFormat.EXPLAINER,
            PostFormat.STORY,
        )
        seed = int(hashlib.sha256(event.event_id.encode()).hexdigest()[:8], 16)
        start = seed % len(options)
        recent = set(recent_angles[-6:])
        # Record formats as explicit angles so recent history can rotate them.
        for offset in range(len(options)):
            candidate = options[(start + offset) % len(options)]
            if f"format:{candidate.value}" not in recent:
                return candidate
        return options[start]

    @staticmethod
    def _has_trader_value(event: MarketContentEvent, selected: list[EditorialEvidence]) -> bool:
        facts = {item.fact_type: item for item in selected}
        kind = event.event_type.value
        if kind == "LEAD_LAG_SHIFT":
            return bool({"spot_confirmation", "futures_confirmation"} & facts.keys())
        if kind == "FUNDING_EXTREME":
            funding = facts.get("funding")
            return bool(funding and funding.raw_value is not None and abs(funding.raw_value) >= 0.005)
        if kind == "BASIS_ANOMALY":
            basis = facts.get("basis")
            return bool(basis and basis.raw_value is not None and abs(basis.raw_value) >= 0.25)
        if kind == "LIQUIDATION_BURST":
            # Some legitimate liquidation events carry price/flow context but
            # no notional count (for example, when the venue feed is partial).
            # Upstream acceptance already checks the liquidation event itself.
            return bool(
                facts.keys() & {"liquidations", "liquidation_count"}
                or {"price", "delta"} <= facts.keys()
            )
        if kind == "TREND_MARKET_READING":
            groups = {item.source_group for item in selected}
            return (
                "price" in groups
                and len(groups) >= 3
                and bool(groups & {"trade_flow", "market_momentum", "cross_market", "spot_confirmation", "futures_confirmation"})
                and bool(groups & {"market_activity", "orderbook", "derivatives", "large_trades", "liquidations"})
            )
        if kind == "DOMINANCE_LEVEL_BREAK":
            return {"dominance", "crossed_level"} <= facts.keys()
        if kind == "ORDER_BOOK_WALL":
            wall = facts.get("wall_strength")
            volume = facts.get("volume")
            return (
                {"wall_strength", "depth_imbalance", "volume"} <= facts.keys()
                and wall.raw_value is not None
                and wall.raw_value >= 3
                and volume.raw_value is not None
                and volume.raw_value > 0
            )
        if kind == "VOLUME_EXPANSION":
            zscore = facts.get("volume_zscore")
            volume = facts.get("volume")
            return (
                zscore is not None
                and zscore.raw_value is not None
                and zscore.raw_value >= 3
                and volume is not None
                and volume.raw_value is not None
                and volume.raw_value > 0
            )
        required_any = {
            "LIQUIDATION_BURST": {"liquidations", "liquidation_count"},
            "OPEN_INTEREST_EXPANSION": {"open_interest_change"},
            "OPEN_INTEREST_FLUSH": {"open_interest_change"},
            "LIQUIDITY_VACUUM": {"vacuum_score", "depth_imbalance", "slippage"},
            "LARGE_TRADE_CLUSTER": {
                "large_trade_count", "large_trade_notional",
                "large_trade_buy_notional", "large_trade_sell_notional",
            },
            "CVD_PRICE_DIVERGENCE": {"cvd"},
            "BREAKOUT_ATTEMPT": {"price"},
            "FAILED_BREAKOUT": {"price"},
            "SPOT_FUTURES_DIVERGENCE": {
                "spot_confirmation", "futures_confirmation", "basis",
            },
        }
        if kind == "MULTI_EVIDENCE_MARKET_EVENT":
            return len({item.source_group for item in selected}) >= 3
        if kind == "CHART_TECHNICAL_ANALYSIS":
            return bool(event.metadata.get("chart_studio", {}).get("report_id")) and {
                "price", "ema20", "rsi14"
            } <= facts.keys()
        if kind in required_any:
            available = facts.keys() & required_any[kind]
            if kind == "CVD_PRICE_DIVERGENCE":
                return bool(available) and bool({"price", "delta"} & facts.keys())
            if kind in {"BREAKOUT_ATTEMPT", "FAILED_BREAKOUT"}:
                return bool(available) and bool(
                    {"volume", "trade_rate", "delta", "cvd"} & facts.keys()
                )
            return bool(available)
        return False

    @staticmethod
    def _secondary(selected: list[EditorialEvidence]) -> str:
        if len(selected) < 2:
            return ""
        return f"يتزامن ذلك مع تغير في {selected[1].display_name}."


class ClosingBuilder:
    """Compose an event-specific closing from semantic context, never a fixed sentence."""

    EVENT_FOCUS: ClassVar[dict[str, tuple[str, str]]] = {
        "DOMINANCE_LEVEL_BREAK": ("هيمنة السوق", "استمرار العبور أو عودة النسبة أسفل المستوى"),
        "BASIS_ANOMALY": ("الفارق بين السوقين", "استعادة نطاقه المعتاد"),
        "FUNDING_EXTREME": ("ضغط التمويل", "تراجع حساسية المراكز"),
        "OPEN_INTEREST_FLUSH": ("خروج الرافعة", "استقرار إيقاع السوق بعد التفريغ"),
        "OPEN_INTEREST_EXPANSION": ("تراكم المراكز", "قدرة السعر على امتصاص الرافعة"),
        "LEAD_LAG_SHIFT": ("انتقال قيادة الحركة", "مشاركة السوق المتأخر"),
        "LIQUIDATION_BURST": ("أثر التصفيات", "هدوء ضغط إغلاق المراكز"),
        "ORDER_BOOK_WALL": ("جدار السيولة", "ثبات العمق قرب السعر"),
        "LIQUIDITY_VACUUM": ("فراغ السيولة", "عودة العمق إلى المنطقة"),
        "FAILED_BREAKOUT": ("محاولة الاختراق", "استعادة المستوى أو تثبيت الخروج منه"),
    }

    def build(
        self,
        context: EditorialContext,
        strategy: ContentStrategy,
        variation: int = 0,
    ) -> EditorialClosing:
        selected_types = {item.fact_type for item in context.selected_evidence}
        if {"spot_confirmation", "futures_confirmation"} <= selected_types:
            confirmation = "توافق الفوري والعقود حاضر في القراءة"
            confirmation_state = "cross_market_confirmed"
        elif "spot_confirmation" in selected_types:
            confirmation = "السوق الفوري حاضر بينما تأكيد العقود أقل وضوحًا"
            confirmation_state = "spot_only"
        elif "futures_confirmation" in selected_types:
            confirmation = "العقود تقود المشهد دون مشاركة مماثلة من الفوري"
            confirmation_state = "futures_only"
        else:
            confirmation = "التأكيد المتبادل بين السوقين غير مكتمل"
            confirmation_state = "cross_market_unconfirmed"

        focus, resolution = self.EVENT_FOCUS.get(
            context.event_type,
            ("إيقاع الحركة الحالية", "اتساق المؤشرات في القراءة التالية"),
        )
        symbol = f"${context.symbol.removesuffix('USDT')}"
        evidence_names = [item.display_name for item in context.selected_evidence[:2]]
        evidence_phrase = " و".join(evidence_names) or "البيانات المتاحة"

        # Event-specific closing frames for higher diversity
        event_specific_frames = {
            "ORDER_BOOK_WALL": (
                f"في {symbol}، يبقى الاختبار الأهم {resolution}، مع متابعة {evidence_phrase}.",
                f"لا يحسم {focus} وحده حركة {symbol}؛ الأهم {resolution} إلى جانب {evidence_phrase}.",
                f"ما يحدد وزن قراءة {symbol} لاحقًا هو {resolution}، لا المؤشر المنفرد.",
                f"تظل {resolution} نقطة المتابعة الأهم في {symbol}، خصوصًا عند مقارنة {evidence_phrase}.",
                f"ثبات جدار السيولة في {symbol} عند {evidence_phrase} هو المتغيّر الحاسم.",
                f"عند {symbol}: استمرار العمق قرب السعر أم كسر الجدار؟ {resolution} سيحسم.",
            ),
            "LIQUIDITY_VACUUM": (
                f"في {symbol}، يبقى الاختبار الأهم {resolution}، مع متابعة {evidence_phrase}.",
                f"لا يحسم {focus} وحده حركة {symbol}؛ الأهم {resolution} إلى جانب {evidence_phrase}.",
                f"ما يحدد وزن قراءة {symbol} لاحقًا هو {resolution}، لا المؤشر المنفرد.",
                f"تظل {resolution} نقطة المتابعة الأهم في {symbol}، خصوصًا عند مقارنة {evidence_phrase}.",
                f"عودة السيولة إلى {symbol} عند {evidence_phrase} ستحدد اتجاه الحركة التالية.",
                f"في {symbol}: هل يملأ المشترون فراغ السيولة؟ المتابعة في {evidence_phrase}.",
            ),
        }

        frames = event_specific_frames.get(
            context.event_type,
            (
                f"في {symbol}، يبقى الاختبار الأهم {resolution}، مع متابعة {evidence_phrase}.",
                f"لا يحسم {focus} وحده حركة {symbol}؛ الأهم {resolution} إلى جانب {evidence_phrase}.",
                f"ما يحدد وزن قراءة {symbol} لاحقًا هو {resolution}، لا المؤشر المنفرد.",
                f"تظل {resolution} نقطة المتابعة الأهم في {symbol}، خصوصًا عند مقارنة {evidence_phrase}.",
            ),
        )
        closing_text = frames[variation % len(frames)]
        if context.conflicting_evidence:
            closing_text += " توجد قراءة معاكسة، لذلك يظل الاستنتاج مؤقتًا."
        elif context.confidence >= 85:
            closing_text += " الأدلة المختارة متماسكة حاليًا، مع بقاء القراءة قابلة للتغير."
        else:
            closing_text += " الثقة متوسطة، وأي قراءة لاحقة قد تغيّر هذا التقييم."
        if {"spot_confirmation", "futures_confirmation"} & selected_types:
            closing_text += f" {confirmation}."
        closing_text = unicodedata.normalize("NFC", closing_text)
        prior_closings = [_closing_from_text(text) for text in context.recent_content_history]
        closing_similarity = maximum_similarity(closing_text, prior_closings)
        source_context = {
            "event_type": context.event_type,
            "content_angle": context.content_angle,
            "selected_evidence": [item.fact_type for item in context.selected_evidence],
            "confirmation_state": confirmation_state,
            "conflicts": len(context.conflicting_evidence),
            "style": strategy.style.value,
        }
        return EditorialClosing(
            closing_text=closing_text,
            closing_fingerprint=hashlib.sha256(closing_text.encode("utf-8")).hexdigest(),
            closing_similarity=round(closing_similarity, 4),
            reason=f"{context.event_type}:{confirmation_state}:{strategy.style.value}",
            source_context=source_context,
        )


class OpeningBuilder:
    """Compose a structurally varied lead from verified editorial context."""

    _SEVERITY: ClassVar[dict[str, str]] = {
        "low": "هادئة",
        "medium": "واضحة",
        "high": "قوية",
        "critical": "استثنائية",
    }

    def build(
        self,
        context: EditorialContext,
        strategy: ContentStrategy,
        variation: int = 0,
        references: list[dict] | None = None,
    ) -> EditorialOpening:
        selected_types = {item.fact_type for item in context.selected_evidence}
        if {"spot_confirmation", "futures_confirmation"} <= selected_types:
            confirmation_state = "cross_market_confirmed"
        elif "spot_confirmation" in selected_types:
            confirmation_state = "spot_only"
        elif "futures_confirmation" in selected_types:
            confirmation_state = "futures_only"
        else:
            confirmation_state = "cross_market_unconfirmed"

        symbol = f"${context.symbol.removesuffix('USDT')}"
        seed = int(hashlib.sha256(context.event_id.encode()).hexdigest()[:8], 16)
        headlines = {
            "TREND_MARKET_READING": (
                f"ماذا تخبرنا حركة {symbol} الآن؟",
                f"{symbol}: الزخم أمام اختبار السيولة",
                f"السعر وحده لا يكفي لقراءة {symbol}",
                f"{symbol} | اختبار اتساق السعر والتدفق",
                f"نشاط {symbol} يلفت النظر؛ والتأكيد في التفاصيل",
            ),
            "LIQUIDATION_BURST": (
                f"{symbol} بعد موجة تصفيات: هل امتص السوق الضغط؟",
                f"التصفيات ترفع حساسية الحركة في {symbol}",
                f"ما بعد التصفيات أهم من حجمها في {symbol}",
            ),
            "OPEN_INTEREST_EXPANSION": (
                f"المراكز المفتوحة تتوسع في {symbol}",
                f"{symbol}: تراكم المراكز يرفع حساسية السوق",
                f"نمو المراكز لا يحسم اتجاه {symbol}",
            ),
            "OPEN_INTEREST_FLUSH": (
                f"انكماش المراكز يعيد تشكيل حركة {symbol}",
                f"{symbol}: خروج المراكز يسبق سؤال الاستقرار",
                f"ماذا يعني تراجع المراكز المفتوحة في {symbol}؟",
            ),
            "FUNDING_EXTREME": (
                f"تكلفة التمويل تلفت النظر في {symbol}",
                f"{symbol}: التمويل يكشف ازدحامًا محتملًا في العقود",
                f"قراءة التمويل في {symbol} تحتاج سياقًا",
            ),
            "BASIS_ANOMALY": (
                f"تسعير الفوري والعقود يتباعد في {symbol}",
                f"{symbol}: ماذا يقول فارق السوقين؟",
                f"الفارق بين السوقين يضع {symbol} تحت المراقبة",
            ),
            "SPOT_FUTURES_DIVERGENCE": (
                f"الفوري والعقود لا يتحركان معًا في {symbol}",
                f"{symbol}: هل يلحق الفوري بحركة العقود؟",
                f"تباين السوقين يترك حركة {symbol} بلا تأكيد كامل",
            ),
            "ORDER_BOOK_WALL": (
                f"سيولة دفتر الأوامر تختبر حركة {symbol}",
                f"{symbol}: هل يصمد جدار الأوامر؟",
                f"جدار السيولة في {symbol} يحتاج اختبار التنفيذ",
                f"عند {symbol}: عرض الشراء يحد من امتداد الحركة الصاعدة",
                f"سيولة {symbol} تتركز عند مستوى واحد؛ ماذا يعني ذلك؟",
                f"جدار أوامر بارز على {symbol}؛ المتابعة في عمق الدفتر",
            ),
            "LIQUIDITY_VACUUM": (
                f"ضعف العمق قد يسرّع حركة {symbol}",
                f"{symbol}: السيولة القريبة هي موضع الاختبار",
                f"فراغ السيولة يرفع حساسية حركة {symbol}",
                f"عند {symbol}: غياب أوامر الشراء قرب السعر يفتح المجال للحركة",
                f"منطقة سيولة منخفضة تختبر استجابة {symbol}",
                f"فراغ في دفتر {symbol}؛ أي أمر صغير قد يحرك السعر",
            ),
            "LARGE_TRADE_CLUSTER": (
                f"الصفقات الكبيرة تختبر استجابة {symbol}",
                f"{symbol}: النشاط الكبير لا يكفي وحده للحسم",
                f"ما الذي تقوله الصفقات الكبيرة عن {symbol}؟",
            ),
            "CVD_PRICE_DIVERGENCE": (
                f"السعر والتدفق يقدمان إشارتين مختلفتين في {symbol}",
                f"{symbol}: هل يمتص السوق ضغط الصفقات؟",
                f"انفصال التدفق عن السعر يستحق المتابعة في {symbol}",
            ),
            "FAILED_BREAKOUT": (
                f"محاولة الاختراق لم تثبت في {symbol}",
                f"{symbol}: استعادة النطاق تختبر أثر الاختراق الفاشل",
                f"رفض سعري أم توقف مؤقت؟ قراءة حركة {symbol}",
            ),
            "BREAKOUT_ATTEMPT": (
                f"{symbol} يختبر الخروج من نطاقه",
                f"محاولة الاختراق في {symbol} تنتظر تأكيدًا",
                f"الثبات هو الاختبار التالي لحركة {symbol}",
            ),
            "VOLUME_EXPANSION": (
                f"نشاط التداول يتوسع في {symbol}",
                f"{symbol}: هل يواكب السعر زيادة النشاط؟",
                f"ارتفاع الحجم يحتاج استجابة سعرية في {symbol}",
            ),
            "DOMINANCE_LEVEL_BREAK": (
                f"مستوى هيمنة مهم يتغير في {symbol}",
                f"{symbol}: عبور مستوى الهيمنة يحتاج متابعة",
                f"ماذا يعني كسر مستوى {symbol}؟",
            ),
            "LEAD_LAG_SHIFT": (
                f"قيادة الحركة تتغير بين السوقين في {symbol}",
                f"{symbol}: أي السوقين يقود الحركة الآن؟",
                f"تبدل القيادة يحتاج تأكيد السوق الآخر في {symbol}",
            ),
            "MULTI_EVIDENCE_MARKET_EVENT": (
                f"أكثر من مؤشر يرسم صورة {symbol}",
                f"{symbol}: قراءة مترابطة عبر عدة مؤشرات",
                f"ما الذي يجمع إشارات السوق حول {symbol}؟",
            ),
        }.get(
            context.event_type,
            (
                f"قراءة السوق لـ{symbol}: ما الذي يستحق المتابعة؟",
                f"{symbol}: تفاصيل الحركة أهم من عنوانها",
                f"ما الذي تغيّر في حركة {symbol}؟",
            ),
        )
        if context.event_type == "TREND_MARKET_READING":
            change = next(
                (item for item in context.selected_evidence if item.fact_type == "price_change_24h"),
                None,
            )
            if change and change.raw_value is not None:
                magnitude = change.display_value.replace("−", "", 1).replace("-", "", 1)
                if change.raw_value > 0:
                    movement_headline = (
                        f"{symbol} ارتفع {magnitude}؛ هل يواكبه حجم التداول؟"
                    )
                elif change.raw_value < 0:
                    movement_headline = (
                        f"{symbol} تراجع {magnitude}؛ ما الذي يقوله النشاط؟"
                    )
                else:
                    movement_headline = (
                        f"{symbol}: تغير محدود؛ هل يظهر النشاط اتجاهًا أوضح؟"
                    )
                headlines = (movement_headline, *headlines)

            def headline_shape(text: str) -> str:
                text = re.sub(r"\$[A-Z0-9]+", "$COIN", text.upper())
                return re.sub(r"\s+", " ", text).strip()

            recent_shapes = {
                headline_shape(text.split("\n", 1)[0])
                for text in context.recent_content_history[:4]
                if text
            }
            start = variation % len(headlines)
            for offset in range(len(headlines)):
                candidate = headlines[(start + offset) % len(headlines)]
                if headline_shape(candidate) not in recent_shapes:
                    break
        elif context.event_type in {"BASIS_ANOMALY", "FUNDING_EXTREME", "LIQUIDATION_BURST", "OPEN_INTEREST_EXPANSION", "OPEN_INTEREST_FLUSH", "VOLUME_EXPANSION", "LARGE_TRADE_CLUSTER", "CVD_PRICE_DIVERGENCE", "SPOT_FUTURES_DIVERGENCE", "LEAD_LAG_SHIFT"} and strategy.style == WritingStyle.ENGAGING:
            # Lead with the observed change and a useful reader question. This
            # keeps the event specific while avoiding unsupported predictions.
            lead_fact = next(
                (item for item in context.selected_evidence
                 if item.fact_type in EVENT_EVIDENCE_PRIORITY.get(context.event_type, [])),
                context.selected_evidence[0] if context.selected_evidence else None,
            )
            if lead_fact:
                magnitude = lead_fact.display_value
                headline_by_fact = {
                    "basis": f"{symbol}: فارق السوقين عند {magnitude}؛ ما الذي يفسر التباعد؟",
                    "funding": f"تمويل {symbol} عند {magnitude}؛ ماذا يقول عن كلفة المراكز؟",
                    "liquidations": f"تصفيات {symbol} بلغت {magnitude}؛ كيف استجاب السعر؟",
                    "open_interest_change": f"المراكز المفتوحة في {symbol} تغيّرت {magnitude}؛ ماذا تغيّر معها؟",
                    "quote_volume_24h": f"نشاط {symbol} يسجل {magnitude}؛ أين يظهر أثره؟",
                    "volume": f"حجم التداول في {symbol} عند {magnitude}؛ كيف تحرك السعر؟",
                    "large_trade_notional": f"صفقات كبيرة بقيمة {magnitude} على {symbol}؛ كيف استجاب السعر؟",
                    "large_trade_buy_notional": f"شراء كبير بقيمة {magnitude} على {symbol}؛ أين ظهر أثره؟",
                    "large_trade_sell_notional": f"بيع كبير بقيمة {magnitude} على {symbol}؛ كيف امتصه السوق؟",
                    "cvd": f"تدفق {symbol} عند {magnitude}؛ ماذا يقول عن الحركة؟",
                    "lead_lag": f"قيادة الحركة تتغير في {symbol}؛ من يؤكدها؟",
                    "spot_confirmation": f"السوق الفوري يشارك في حركة {symbol}؛ ما الخطوة التالية؟",
                    "futures_confirmation": f"العقود تقود حركة {symbol}؛ أين التأكيد؟",
                }
                candidate = headline_by_fact.get(
                    lead_fact.fact_type,
                    headlines[(seed + variation) % len(headlines)],
                )
                if variation % 2:
                    candidate = headlines[(seed + variation) % len(headlines)]
        else:
            candidate = headlines[(seed + variation) % len(headlines)]
        opening_text = unicodedata.normalize("NFC", candidate)
        # Editorial hooks should carry at least one selected fact so the
        # promise in the headline is immediately grounded in the post.
        if context.selected_evidence and context.event_type != "TREND_MARKET_READING":
            first = context.selected_evidence[0]
            second = next(
                (item for item in context.selected_evidence[1:]
                 if item.display_value and item.display_value != first.display_value),
                None,
            )
            first_fact = first.display_name
            second_fact = second.display_name if second else ""
            observation = f"{first_fact} {first.display_value}"
            if second:
                observation += f"، و{second_fact} {second.display_value}"
            state = {
                "cross_market_confirmed": "والسوقان متوافقان",
                "spot_only": "والفوري حاضر في الحركة",
                "futures_only": "والعقود تقود الحركة",
                "cross_market_unconfirmed": "والتأكيد بين السوقين غير مكتمل",
            }[confirmation_state]
            openings = (
                f"{symbol}: {observation}؛ {state}. ماذا تعني القراءة؟",
                f"ما الذي تغيّر في {symbol}؟ {observation}؛ {state}.",
                f"قراءة {symbol} تبدأ من {observation}؛ {state}.",
                f"{first_fact} في {symbol} عند {first.display_value}؛ {second_fact} عند {second.display_value if second else first.display_value}. ما السياق؟",
                f"بين {first.display_name} و{second.display_name if second else 'السعر'}، تظهر قراءة {symbol}: {first.display_value}.",
                f"{symbol} في لقطة مختلفة: {first.display_name} {first.display_value} مع {state}.",
            )
            candidate = openings[(variation + (strategy.style == WritingStyle.STORYTELLING)) % len(openings)]
            opening_text = unicodedata.normalize("NFC", candidate)
        if context.event_type in SQUARE_GROWTH_EVENT_TYPES:
            facts_by_type = {item.fact_type: item for item in context.selected_evidence}
            if context.event_type == "DOMINANCE_LEVEL_BREAK":
                crossed = facts_by_type.get("crossed_level")
                current = facts_by_type.get("dominance")
                if crossed and current:
                    opening_text = (
                        f"{symbol}: عبور {crossed.display_value}؛ "
                        f"القراءة الحالية {current.display_value}."
                    )
            elif context.event_type == "VOLUME_EXPANSION":
                zscore = facts_by_type.get("volume_zscore")
                if zscore:
                    opening_text = (
                        f"{symbol}: قفزة حجم عند {zscore.display_value}."
                    )
            else:
                wall = facts_by_type.get("wall_strength")
                if wall:
                    opening_text = (
                        f"{symbol}: جدار أوامر بقوة {wall.display_value}."
                    )
            opening_text = unicodedata.normalize("NFC", opening_text)
        reference_rows = references or [
            {"draft_id": None, "text": text} for text in context.recent_content_history
        ]
        matches = []
        for row in reference_rows:
            prior = row.get("text") or ""
            prior_opening = prior.split("\n\n", 1)[0]
            if prior_opening:
                matches.append((similarity(opening_text, prior_opening), row, prior_opening))
        highest = max(matches, key=lambda item: item[0], default=(0.0, {}, ""))
        source_context = {
            "event_type": context.event_type,
            "content_angle": context.content_angle,
            "selected_evidence": [item.fact_type for item in context.selected_evidence],
            "market": context.market,
            "style": strategy.style.value,
            "severity": context.severity,
            "confirmation_state": confirmation_state,
            "conflicts": len(context.conflicting_evidence),
        }
        return EditorialOpening(
            opening_text=opening_text,
            opening_fingerprint=hashlib.sha256(opening_text.encode("utf-8")).hexdigest(),
            opening_similarity=round(highest[0], 4),
            opening_reason=(
                f"{context.event_type}:{confirmation_state}:{strategy.style.value}"
            ),
            source_context=source_context,
            highest_matching_draft_id=highest[1].get("draft_id"),
            highest_matching_text_excerpt=_safe_excerpt(highest[2]),
        )


def build_editorial_context(event: MarketContentEvent, selected: list[EditorialEvidence], unavailable: list[str], strategy: ContentStrategy, history: list[str]) -> EditorialContext:
    supporting = [item for item in selected if item.relation in {"supports", "partial"}]
    conflicting = [item for item in selected if item.relation == "contradicts"]
    uncertainty = "توجد قراءة معاكسة تستحق الحذر." if conflicting else "استمرار الحركة يحتاج تأكيدًا من تدفق السوق الفعلي."
    suitable = [strategy.style]
    unsuitable = [WritingStyle.PROFESSIONAL_HUMOR] if not strategy.humor_allowed else []
    return EditorialContext(
        event_id=event.event_id, symbol=event.symbol, market=event.market,
        event_type=event.event_type.value,
        event_description_ar=EVENT_LABELS.get(event.event_type.value, event.summary_hint),
        event_score=event.event_score, confidence=event.confidence_score,
        severity=event.severity, novelty=event.novelty_score, freshness=event.freshness_status,
        direction=event.direction,
        selected_evidence=selected, supporting_evidence=supporting,
        conflicting_evidence=conflicting, unavailable_evidence=unavailable,
        primary_insight=strategy.primary_insight, secondary_insight=strategy.secondary_insight,
        uncertainty=uncertainty,
        market_narrative=f"تتحرك {event.symbol.removesuffix('USDT')} ضمن سياق {strategy.content_angle}.",
        content_angle=strategy.content_angle, suitable_styles=suitable,
        unsuitable_styles=unsuitable,
        allowed_numerical_facts=[
            *[item.display_value for item in selected],
            *(
                ["EMA 20 EMA 50 EMA 200 RSI 14 MACD 12 26 9 ATR 14 volume 20"]
                if event.event_type.value == "CHART_TECHNICAL_ANALYSIS"
                else []
            ),
        ],
        forbidden_claims=FORBIDDEN, recent_content_history=history,
        event_metadata=event.metadata,
    )


class EditorialWriterProvider:
    name = "editorial_local"

    def generate(
        self,
        context: EditorialContext,
        strategy: ContentStrategy,
        variation: int = 0,
        references: list[dict] | None = None,
    ) -> dict:
        opening_result = OpeningBuilder().build(
            context, strategy, variation, references=references
        )
        headline = opening_result.opening_text
        closing_result = ClosingBuilder().build(context, strategy, variation)
        closing = closing_result.closing_text
        paragraphs = self._professional_brief(
            context,
            strategy,
            variation,
            headline=headline,
            closing=closing,
        )
        tags = self._hashtags(context)
        text = unicodedata.normalize("NFC", "\n\n".join(part for part in paragraphs + [" ".join(tags)] if part))
        validate_editorial_text(text, context)
        body_parts = [part for part in paragraphs[1:] if part]
        return {
            "headline": headline,
            "hook": body_parts[0] if body_parts else "",
            "body": "\n\n".join(body_parts),
            "closing": closing,
            "hashtags": tags,
            "humor_level": 0,
            "humor_used": False,
            "opening_fingerprint": opening_result.opening_fingerprint,
            "opening_similarity": opening_result.opening_similarity,
            "opening_reason": opening_result.opening_reason,
            "opening_source_context": opening_result.source_context,
            "opening_highest_matching_draft_id": opening_result.highest_matching_draft_id,
            "opening_highest_matching_text_excerpt": opening_result.highest_matching_text_excerpt,
            "closing_fingerprint": closing_result.closing_fingerprint,
            "closing_similarity": closing_result.closing_similarity,
            "closing_reason": closing_result.reason,
            "closing_source_context": closing_result.source_context,
            "full_text": text,
            "final_rendered_text": text,
        }

    @classmethod
    def _professional_brief(
        cls,
        context: EditorialContext,
        strategy: ContentStrategy,
        variation: int,
        *,
        headline: str,
        closing: str,
    ) -> list[str]:
        """Write an evidence-led market note in natural Arabic.

        Keep the interpretation useful without turning a detected event into a
        trade call. Facts stay tied to selected evidence; the final paragraph
        tells readers what would confirm or weaken the reading.
        """
        symbol = f"${context.symbol.removesuffix('USDT')}"
        thesis = cls._event_thesis(context.event_type, context.direction)
        facts = [
            (item, cls._plain_evidence(item))
            for item in context.selected_evidence[:4]
        ]
        facts = [(item, text) for item, text in facts if text]
        if context.event_type == "TREND_MARKET_READING" and len(facts) > 2:
            # Keep trend notes concise and make each variant earn its space:
            # rotate the second supporting fact while retaining the lead fact.
            tail = facts[1:]
            offset = (variation // 2) % len(tail)
            facts = [facts[0], *tail[offset:] + tail[:offset]]
            if variation % 3 == 0:
                facts = facts[:2]
            else:
                facts = facts[:3]
        fact_text = " ".join(
            (
                f"في المقابل، {text}"
                if item.relation == "contradicts"
                else text
            )
            for item, text in facts
        )
        selected_types = {item.fact_type for item in context.selected_evidence}
        confirm, invalidate = cls._scenario_rules(
            context.event_type, selected_types=selected_types
        )
        confirm = confirm.rstrip(".؛، ")
        invalidate = invalidate.rstrip(".؛، ")
        evidence_intro = (
            "وتُقرأ هذه الإشارة مع بقية السوق: "
            if variation % 4 == 0
            else "أما التفاصيل التي تضع الحركة في سياقها فهي: "
            if variation % 4 == 1
            else "وتظهر الصورة الأوسع عند جمع المؤشرات المتاحة: "
            if variation % 4 == 2
            else "في البيانات نفسها، تبرز القراءات الآتية: "
        )
        monitor = f"شرط التأكيد: {confirm}. متى تضعف القراءة؟ {invalidate}."
        lead = (
            thesis if variation % 2 == 0
            else f"في {symbol}، المهم ما تكشفه الحركة عن بنية السوق. {thesis}"
        )
        evidence_paragraph = f"{evidence_intro}{fact_text}".strip()
        questions = {
            "LIQUIDATION_BURST": "هل هدأ ضغط التصفيات مع تماسك السعر؟",
            "FUNDING_EXTREME": "هل تغيّرت كلفة التمويل مع حركة السعر والمراكز؟",
            "LARGE_TRADE_CLUSTER": "كيف استجاب السعر للصفقات الكبيرة؟",
            "VOLUME_EXPANSION": "هل يستمر الحجم فوق مستوى النشاط المعتاد في القراءة التالية؟",
            "ORDER_BOOK_WALL": "هل يبقى الجدار مدعوماً بالحجم والعمق عند التنفيذ؟",
            "DOMINANCE_LEVEL_BREAK": "هل تستقر الهيمنة أعلى المستوى أم تعود دونه؟",
            "CVD_PRICE_DIVERGENCE": "هل يؤكد السعر اتجاه التدفق أم يواصل الاختلاف عنه؟",
            "BREAKOUT_ATTEMPT": "هل يثبت السعر خارج النطاق مع استمرار النشاط؟",
        }
        question = questions.get(
            context.event_type,
            "أي قراءة ستؤكدها حركة السعر والتدفق في الخطوة التالية؟",
        )
        evidence_lines = [text for _, text in facts]
        if context.event_type == "TREND_MARKET_READING":
            evidence_lines = list(dict.fromkeys(
                evidence_lines + [
                    cls._plain_evidence(item)
                    for item in context.selected_evidence
                    if cls._plain_evidence(item)
                ]
            ))
        evidence_block = "الأدلة المهمة:\n" + "\n".join(f"• {text}" for text in evidence_lines)
        reading = f"القراءة: {lead}"
        if context.event_type == "TREND_MARKET_READING":
            trend_leads = (
                f"الترند في {symbol} يهم بقدر ما يسانده النشاط الفعلي.",
                f"حركة {symbol} الحالية تجمع تغير السعر مع إشارات من أكثر من جانب.",
                f"في {symbol}، قراءة السعر تصبح أوضح عند مقارنتها بالتدفق والسيولة.",
                f"المشهد في {symbol} لا يختصره اتجاه السعر وحده.",
                f"نشاط {symbol} يلفت النظر؛ جودة التأكيد أهم من سرعة الحركة.",
                f"السؤال في {symbol}: هل تشارك بقية السوق في حركة السعر؟",
            )
            question = (
                "هل يساند حجم التداول حركة السعر أم يسبقها فقط؟",
                "ما الذي يؤكد أن النشاط يتحول إلى حركة مستمرة؟",
                "هل تتفق قراءة التدفق مع الاتجاه الظاهر في السعر؟",
                "أي مؤشر سيحسم قوة الحركة في القراءة التالية؟",
                "هل تصمد الحركة إذا تراجع النشاط؟",
                "أين يظهر التأكيد الأقوى: في السعر أم التدفق؟",
            )[variation % 6]
        trend_leads = (
            f"الترند في {symbol} يهم بقدر ما يسانده النشاط الفعلي.",
            f"حركة {symbol} الحالية تجمع تغير السعر مع إشارات من أكثر من جانب.",
            f"في {symbol}، قراءة السعر تصبح أوضح عند مقارنتها بالتدفق والسيولة.",
            f"المشهد في {symbol} لا يختصره اتجاه السعر وحده.",
            f"نشاط {symbol} يلفت النظر؛ جودة التأكيد أهم من سرعة الحركة.",
            f"السؤال في {symbol}: هل تشارك بقية السوق في حركة السعر؟",
        )
        # Rotate six genuinely different layouts while keeping the same
        # essential editorial promises: clear interpretation, evidence,
        # confirmation condition and a falsifying condition.
        if context.event_type == "TREND_MARKET_READING":
            trend_leads = (
                f"الترند في {symbol} يهم بقدر ما يسانده النشاط الفعلي.",
                f"حركة {symbol} الحالية تجمع تغير السعر مع إشارات من أكثر من جانب.",
                f"في {symbol}، قراءة السعر تصبح أوضح عند مقارنتها بالتدفق والسيولة.",
                f"المشهد في {symbol} لا يختصره اتجاه السعر وحده.",
                f"نشاط {symbol} يلفت النظر؛ جودة التأكيد أهم من سرعة الحركة.",
                f"السؤال في {symbol}: هل تشارك بقية السوق في حركة السعر؟",
            )
            trend_monitoring = (
                "التأكيد يظهر إذا تحرك السعر والتدفق في اتجاه واحد؛ ويضعف إذا افترقا.",
                "راقب مشاركة الحجم والسيولة. تراجع المشاركة يضعف قراءة استمرار الحركة.",
                "توافق المؤشرات يدعم القراءة الحالية؛ اختلافها يعيد الاتجاه إلى دائرة الاحتمال.",
                "ما يستحق المتابعة هو استمرار الأثر في السعر، لا بقاء الرقم منفردًا.",
                "تحتاج الحركة مشاركة متجددة. فتور النشاط مع انعكاس السعر يضعفها.",
                "اختبار القراءة التالي هو ثبات السعر مع استمرار التدفق والسيولة.",
            )
            trend_readings = (
                f"القراءة: {trend_leads[0]}",
                f"المشهد: {trend_leads[1]}",
                f"ما تعنيه الحركة: {trend_leads[2]}",
                f"الخلاصة: {trend_leads[3]}",
                f"قراءة أولية: {trend_leads[4]}",
                f"السؤال الأهم: {trend_leads[5]}",
            )
            layouts = (
                [headline, question, trend_readings[0], evidence_block, monitor, closing],
                [headline, trend_readings[1], "تفاصيل السوق:\n" + "\n".join(evidence_lines), trend_monitoring[1], closing],
                [headline, "المؤشرات المرصودة:\n" + "\n".join(evidence_lines), trend_readings[2], trend_monitoring[2], closing],
                [headline, trend_readings[3], trend_monitoring[3], "البيانات الداعمة:\n" + "\n".join(evidence_lines), closing],
                [headline, question, "لقطة الأرقام:\n" + "\n".join(evidence_lines), trend_readings[4], trend_monitoring[4], closing],
                [headline, trend_readings[5], "ما نعرفه من البيانات:\n" + "\n".join(evidence_lines), trend_monitoring[5], closing],
            )
        else:
            layouts = (
            [headline, question, reading, evidence_block, monitor, closing],
            [
                headline,
                question,
                reading,
                "البيانات: " + " | ".join(
                    f"{item.display_name}: {item.display_value}" for item, _ in facts
                ),
                monitor,
            ],
            [headline, evidence_block, reading, monitor, question, closing],
            [headline, "بدأت الصورة من هذه الملاحظة: " + fact_text, reading, monitor, closing],
            [headline, question, evidence_paragraph, reading, monitor, closing],
            [headline, reading, "ما الذي تقوله الأرقام؟\n" + "\n".join(evidence_lines), monitor, closing],
            )
        # Strategy selection now controls the visible structure, not only
        # analytics metadata. Keep one evidence block and one confirmation
        # condition in every format; vary the reader's route through them.
        if context.event_type == "TREND_MARKET_READING":
            paragraphs = layouts[variation % len(layouts)]
        elif strategy.post_format == PostFormat.QUESTION:
            paragraphs = [headline, question, reading, evidence_block, monitor, closing]
        elif strategy.post_format == PostFormat.EXPLAINER:
            concept, meaning = EVENT_CONCEPTS.get(
                context.event_type,
                ("هذه الإشارة", "وصف للحركة الحالية لا يكفي وحده لحسم الاتجاه"),
            )
            paragraphs = [
                headline,
                f"ما المقصود؟ {concept}: {meaning}.",
                evidence_block,
                f"القراءة: ما دلالته هنا؟ {lead}",
                monitor,
                closing,
            ]
        elif strategy.post_format == PostFormat.STORY:
            first_fact = facts[0][1] if facts else "تغيرت قراءة السوق في هذه اللحظة."
            second_fact = facts[1][1] if len(facts) > 1 else ""
            sequence = f"تبدأ اللقطة بـ {first_fact}"
            if second_fact:
                sequence += f" ثم نضعها بجوار قراءة أخرى: {second_fact}"
            paragraphs = [headline, sequence, f"القراءة: الربط بين القراءتين: {lead}", evidence_block, monitor, closing]
        elif strategy.post_format == PostFormat.QUICK_BRIEF:
            compact_evidence = " | ".join(
                f"{item.display_name}: {item.display_value}" for item, _ in facts[:3]
            )
            paragraphs = [headline, reading, "الأدلة المهمة: " + compact_evidence, monitor, closing]
        else:  # PostFormat.ANALYSIS
            paragraphs = [headline, reading, evidence_block, monitor, closing]
        if context.event_type in SQUARE_GROWTH_EVENT_TYPES:
            paragraphs = [part for part in paragraphs if part != question]
            paragraphs.append(question)
        try:
            trend_rank = int(context.event_metadata.get("trend_rank") or 0)
        except (TypeError, ValueError):
            trend_rank = 0
        if 1 <= trend_rank <= 20:
            paragraphs.insert(
                1,
                (
                    f"تظهر {symbol} ضمن العملات الرائجة الآن، لكن رواجها لا يحدد "
                    f"اتجاهها؛ وزاوية القراءة هنا: {context.content_angle}."
                ),
            )
        return paragraphs

    @staticmethod
    def _plain_evidence(item: EditorialEvidence) -> str:
        value, raw = item.display_value, item.raw_value
        magnitude = value.replace("−", "", 1).replace("-", "", 1)
        phrases = {
            "price_change_24h": f"حركة السعر خلال يوم كامل بلغت {value}.",
            "quote_volume_24h": f"قيمة التداول خلال يوم بلغت {value}، وهو مقياس لحجم المشاركة لا لاتجاهها.",
            "price": f"السعر الآن {value}.",
            "volume": f"حجم التداول المرصود {value}.",
            "trade_rate": f"معدل تنفيذ الصفقات {value}.",
            "delta": (
                f"صافي ضغط الشراء والبيع يميل إلى المشترين بقيمة {value}."
                if raw is not None and raw > 0
                else f"صافي ضغط الشراء والبيع يميل إلى البائعين بقيمة {value}."
                if raw is not None and raw < 0
                else f"صافي تدفق الصفقات قريب من التعادل عند {value}."
            ),
            "cvd": (
                f"صافي التدفق التراكمي موجب عند {value}." if raw is not None and raw > 0
                else f"صافي التدفق التراكمي سالب عند {value}." if raw is not None and raw < 0
                else f"التدفق التراكمي قريب من التعادل عند {value}."
            ),
            "buy_volume": f"تنفيذ المشترين بلغ {value}.",
            "sell_volume": f"تنفيذ البائعين بلغ {value}.",
            "large_trade_count": f"رُصدت {value} صفقة كبيرة.",
            "large_trade_notional": f"بلغت قيمة نشاط المحافظ الكبيرة {value}.",
            "large_trade_buy_notional": f"بلغ شراء المحافظ الكبيرة {value}.",
            "large_trade_sell_notional": f"بلغ بيع المحافظ الكبيرة {value}.",
            "liquidations": f"التصفيات المرصودة تقارب {value}.",
            "liquidation_count": f"عدد التصفيات {value}.",
            "open_interest": f"المراكز المفتوحة تقارب {value}؛ والرقم وحده لا يوضح جهة تمركزها.",
            "open_interest_change": (
                f"المراكز المفتوحة ارتفعت بنحو {magnitude}." if raw is not None and raw > 0
                else f"المراكز المفتوحة انخفضت بنحو {magnitude}." if raw is not None and raw < 0
                else f"تغير المراكز المفتوحة قريب من الصفر عند {value}."
            ),
            "funding": (
                f"التمويل موجب عند {value}، أي أن مراكز الشراء تدفع دوريًا لمراكز البيع."
                if raw is not None and raw > 0
                else f"التمويل سالب عند {value}، أي أن مراكز البيع تدفع دوريًا لمراكز الشراء."
                if raw is not None and raw < 0
                else f"معدل التمويل قريب من الصفر عند {value}."
            ),
            "basis": (
                f"العقود أعلى من الفوري بنحو {magnitude}." if raw is not None and raw > 0
                else f"العقود أدنى من الفوري بنحو {magnitude}." if raw is not None and raw < 0
                else f"الفارق بين الفوري والعقود قريب من الصفر عند {value}."
            ),
            "orderbook_imbalance": (
                f"دفتر الأوامر يميل إلى جانب الشراء بقراءة {magnitude}." if raw is not None and raw > 0
                else f"دفتر الأوامر يميل إلى جانب البيع بقراءة {magnitude}." if raw is not None and raw < 0
                else f"دفتر الأوامر متوازن نسبيًا عند {value}."
            ),
            "depth_imbalance": (
                f"عمق السوق يميل إلى جانب الشراء بقراءة {magnitude}." if raw is not None and raw > 0
                else f"عمق السوق يميل إلى جانب البيع بقراءة {magnitude}." if raw is not None and raw < 0
                else f"عمق السوق متوازن نسبيًا عند {value}."
            ),
            "bid_ask_ratio": f"نسبة الطلب إلى العرض {value}.",
            "spread": f"الفارق بين أفضل سعر شراء وأفضل سعر بيع {value}.",
            "wall_strength": f"قوة كتلة الأوامر المرصودة {value} قرب السعر.",
            "volume_zscore": f"شذوذ حجم التداول عند {value}.",
            "wall_distance": f"جدار السيولة يبعد قرابة {value} عن السعر.",
            "vacuum_score": f"مؤشر نقص السيولة القريبة عند {value}.",
            "dominance": f"قراءة الهيمنة الحالية {value}.",
            "crossed_level": f"مستوى الهيمنة الذي جرى عبوره {value}.",
            "previous_dominance": f"القراءة السابقة للهيمنة {value}.",
            "spot_confirmation": "السوق الفوري يشارك في الحركة.",
            "futures_confirmation": "سوق العقود يؤكد الحركة.",
            "lead_lag": f"تبدل في قيادة الحركة بين السوقين، بقياس {value}.",
            "slippage": f"الانزلاق السعري المقدر {value}.",
        }
        return phrases.get(item.fact_type, "")

    @staticmethod
    def _event_thesis(event_type: str, direction: str) -> str:
        direction_text = {
            "bullish": "صاعد",
            "bearish": "هابط",
            "mixed": "متباين",
            "neutral": "محايد",
            "unknown": "غير محسوم الاتجاه",
        }.get(direction, "غير محسوم الاتجاه")
        price_movement = {
            "bullish": "صعود السعر",
            "bearish": "هبوط السعر",
            "mixed": "الحركة المتباينة",
            "neutral": "الحركة المحدودة",
            "unknown": "الحركة غير المحسومة",
        }.get(direction, "الحركة غير المحسومة")
        return {
            "TREND_MARKET_READING": f"الميل السعري الحالي {direction_text}، لكن النشاط وحده لا يحسم الاستمرار؛ الأهم اتساق السعر مع التدفق والسيولة.",
            "LIQUIDATION_BURST": "التصفيات تعني إغلاق مراكز وتزيد حساسية السوق؛ لكنها لا تحدد وحدها اتجاه الحركة التالية.",
            "OPEN_INTEREST_FLUSH": f"انكماش المراكز بالتزامن مع {price_movement} يصف خروجًا من السوق، ولا يكفي بمفرده لإثبات انعكاس أو استمرار.",
            "OPEN_INTEREST_EXPANSION": f"زيادة المراكز المفتوحة بالتزامن مع {price_movement} ترفع حساسية الحركة؛ لكنها لا تكشف وحدها كيف توزعت المراكز.",
            "ORDER_BOOK_WALL": "الكتلة الظاهرة في دفتر الأوامر قد تؤثر في السيولة القريبة، ما دامت موجودة عند التنفيذ.",
            "LIQUIDITY_VACUUM": "انخفاض العمق قد يضخم أثر الأوامر على السعر، صعودًا أو هبوطًا.",
            "LARGE_TRADE_CLUSTER": "الصفقات الكبيرة تكشف ارتفاع المشاركة؛ استجابة السعر هي ما يوضح أثرها.",
            "CVD_PRICE_DIVERGENCE": "اختلاف تدفق الصفقات عن السعر يترك تفسير الحركة مفتوحًا بين الامتصاص وضعف المتابعة.",
            "BREAKOUT_ATTEMPT": "اختبار النطاق لا يصبح اختراقًا ثابتًا ما لم يحتفظ السعر بمكاسبه وتدعمه المشاركة.",
            "FAILED_BREAKOUT": "العودة داخل النطاق تضعف محاولة الاختراق؛ واستعادة المنطقة قد تغيّر هذه القراءة.",
            "FUNDING_EXTREME": "التمويل يوضح كلفة التموضع في العقود، وقد يكشف ازدحامًا؛ لكنه ليس إشارة اتجاه منفردة.",
            "BASIS_ANOMALY": "اتساع الفارق يوضح اختلاف التسعير بين الفوري والعقود، وقد يتغير سريعًا مع عودة التوازن.",
            "SPOT_FUTURES_DIVERGENCE": "غياب تأكيد السوق الفوري يجعل تفسير حركة العقود أقل اكتمالًا.",
            "LEAD_LAG_SHIFT": "تبدل السوق القائد مهم إذا استمر وظهر أثره في السوق الآخر.",
            "VOLUME_EXPANSION": f"زيادة النشاط تعني مشاركة أكبر، بينما اتجاه السعر {direction_text}؛ استمرار التوافق بينهما هو موضع الاختبار.",
            "DOMINANCE_LEVEL_BREAK": "عبور مستوى الهيمنة يصف تغير حصة BTC أو USDT من القيمة السوقية، لكنه لا يحسم وحده اتجاه الأسعار.",
            "MULTI_EVIDENCE_MARKET_EVENT": "تلاقي مصادر مستقلة يقوي وصف الحالة الحالية، مع بقاء السيناريو مشروطًا باستمرار التوافق.",
        }.get(event_type, "تصف المؤشرات حالة السوق الحالية؛ واستمرارها يحتاج تأكيدًا من قراءات لاحقة.")

    @staticmethod
    def _scenario_rules(
        event_type: str, selected_types: set[str] | None = None
    ) -> tuple[str, str]:
        selected_types = selected_types or set()
        if event_type == "TREND_MARKET_READING" and not selected_types & {
            "delta", "cvd", "open_interest_change", "funding", "liquidations",
            "large_trade_count", "orderbook_imbalance", "depth_imbalance", "basis",
        }:
            if "spread" in selected_types:
                return (
                    "استمرار حركة السعر مع بقاء حجم التداول والفارق السعري قريبين من القراءات الحالية.",
                    "انعكاس حركة السعر مع تراجع حجم التداول أو اتساع الفارق السعري.",
                )
            return (
                "استمرار حركة السعر مع بقاء حجم التداول عند مستواه المرصود.",
                "انعكاس حركة السعر بالتزامن مع تراجع حجم التداول.",
            )
        return {
            "TREND_MARKET_READING": ("استمرار اتجاه السعر مع بقاء التدفق والسيولة أو المراكز مؤيدة.", "انعكاس التدفق أو ظهور تعارض بين السعر والسيولة والمراكز."),
            "LIQUIDATION_BURST": ("هدوء التصفيات مع ثبات السعر وتحسن التدفق.", "تجدد التصفيات مع استمرار ضعف السعر."),
            "OPEN_INTEREST_FLUSH": ("استقرار السعر بعد خروج المراكز.", "عودة التصفيات وتسارع انخفاض المراكز."),
            "OPEN_INTEREST_EXPANSION": ("توافق نمو المراكز مع الحجم والسعر.", "تراكم المراكز دون تقدم سعري."),
            "ORDER_BOOK_WALL": ("بقاء الجدار وظهور تنفيذ فعلي قربه.", "سحب الجدار أو تجاوزه سريعًا."),
            "LIQUIDITY_VACUUM": ("استمرار ضعف العمق مع تقدم السعر.", "عودة السيولة وانكماش الفارق."),
            "LARGE_TRADE_CLUSTER": ("استمرار الصفقات الكبيرة وتحرك السعر معها.", "امتصاصها دون تقدم سعري."),
            "CVD_PRICE_DIVERGENCE": ("عودة السعر للتوافق مع تدفق الصفقات.", "استمرار الانفصال دون استجابة."),
            "BREAKOUT_ATTEMPT": ("الثبات خارج النطاق مع حجم وتدفق داعمين.", "العودة السريعة داخل النطاق."),
            "FAILED_BREAKOUT": ("استمرار السعر داخل النطاق.", "استعادة منطقة الاختراق والثبات فوقها."),
            "FUNDING_EXTREME": ("استمرار التمويل مع نمو المراكز والسعر.", "عودة التمويل للتوازن وتراجع الازدحام."),
            "BASIS_ANOMALY": ("استمرار الفارق مع تدفق مؤيد.", "انكماشه سريعًا نحو المعتاد."),
            "SPOT_FUTURES_DIVERGENCE": ("لحاق السوق الفوري بالحركة.", "استمرار غياب الفوري وانعكاس العقود."),
            "LEAD_LAG_SHIFT": ("استمرار القيادة واستجابة السوق المتأخر.", "اختفاء القيادة أو انعكاسها."),
            "VOLUME_EXPANSION": ("استمرار الحجم مع تقدم سعري.", "ارتفاع النشاط دون نتيجة سعرية."),
            "DOMINANCE_LEVEL_BREAK": (
                "تأكيد العبور في قراءة لاحقة مع بقاء النسبة على الجانب نفسه من المستوى.",
                "عودة النسبة إلى الجانب الآخر من المستوى المحدد.",
            ),
            "MULTI_EVIDENCE_MARKET_EVENT": ("بقاء السعر والتدفق والسيولة متوافقة.", "ظهور تعارض جديد بين الأدلة."),
        }.get(event_type, ("استمرار توافق السعر والتدفق والسيولة.", "ظهور تعارض في القراءة التالية."))

    @staticmethod
    def _hashtags(context: EditorialContext) -> list[str]:
        base = context.symbol.removesuffix("USDT")
        if context.event_type in SQUARE_GROWTH_EVENT_TYPES:
            tags = [f"#{base}", "#السيولة"]
            if context.market == "futures":
                tags.append("#العقود_الآجلة")
            return tags
        trend_rank = context.event_metadata.get("trend_rank")
        try:
            is_live_trend = 1 <= int(trend_rank) <= 20
        except (TypeError, ValueError):
            is_live_trend = False
        event_tag = {
            "BASIS_ANOMALY": "#العقود_الآجلة",
            "LEAD_LAG_SHIFT": "#زخم_السوق",
            "LIQUIDATION_BURST": "#التصفيات",
            "ORDER_BOOK_WALL": "#السيولة",
            "LARGE_TRADE_CLUSTER": "#الحيتان",
            "OPEN_INTEREST_EXPANSION": "#العقود_الآجلة",
            "OPEN_INTEREST_FLUSH": "#العقود_الآجلة",
            "TREND_MARKET_READING": "#ترند_العملات",
        }.get(context.event_type, "#تحليل_السوق")
        fact_types = {item.fact_type for item in context.selected_evidence}
        evidence_tag = (
            "#الحيتان" if fact_types & {"large_trade_count", "large_trade_notional", "large_trade_buy_notional", "large_trade_sell_notional"}
            else "#التصفيات" if fact_types & {"liquidations", "liquidation_count"}
            else "#العقود_الآجلة" if fact_types & {"open_interest", "open_interest_change", "funding", "basis"}
            else "#السيولة" if fact_types & {"orderbook_imbalance", "depth_imbalance", "spread", "wall_strength", "vacuum_score"}
            else "#تدفق_السوق" if fact_types & {"delta", "cvd", "buy_volume", "sell_volume"}
            else "#تحليل_السوق"
        )
        tags = [f"#{base}"]
        # Apply the trend label to every evidence-backed event on a coin that
        # is actually in the live top 20, not only to generic trend readings.
        if is_live_trend or context.event_type == "TREND_MARKET_READING":
            tags.append("#ترند_العملات")
        tags.extend([event_tag, evidence_tag])
        return list(dict.fromkeys(tags))[:3]


def validate_editorial_text(text: str, context: EditorialContext) -> None:
    if not text or any(marker in text for marker in MOJIBAKE):
        raise ValueError("editorial_unicode_failed")
    if any(phrase.casefold() in text.casefold() for phrase in FORBIDDEN_EDITORIAL):
        raise ValueError("editorial_forbidden_system_phrase")
    if (
        any(term.casefold() in text.casefold() for term in EXTERNAL_PROMOTION_TERMS)
        or EXTERNAL_LINK_PATTERN.search(text)
    ):
        raise ValueError("editorial_external_promotion")
    if context.event_type in text or re.search(
        r"\b(?:price|funding|open_interest|lead_lag|basis)\s*:",
        text,
        re.IGNORECASE,
    ):
        raise ValueError("editorial_internal_name_exposed")
    if any(re.search(rf"(?<![\w]){re.escape(word.casefold())}(?![\w])", text.casefold()) for word in FORBIDDEN):
        raise ValueError("editorial_compliance_failed")
    text.encode("utf-8", errors="strict")


def similarity(a: str, b: str) -> float:
    normalize = lambda value: re.sub(r"\W+", " ", value.casefold()).strip()
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def maximum_similarity(text: str, history: list[str]) -> float:
    return max((similarity(text, prior) for prior in history if prior), default=0.0)


def _safe_excerpt(text: str, maximum: int = 160) -> str:
    compact = " ".join(text.split())
    return compact if len(compact) <= maximum else f"{compact[: maximum - 1]}…"


def _closing_from_text(text: str) -> str:
    return text.rsplit("\n\n", 2)[-2] if "\n\n" in text else text


def structural_similarity_ok(text: str, history: list[str]) -> tuple[bool, float]:
    full = maximum_similarity(text, history)
    opening = text.split("\n\n", 1)[0]
    closing = _closing_from_text(text)
    opening_score = max((similarity(opening, prior.split("\n\n", 1)[0]) for prior in history if prior), default=0.0)
    closing_score = max(
        (similarity(closing, _closing_from_text(prior)) for prior in history if prior),
        default=0.0,
    )
    return (
        full <= MAX_FULL_SIMILARITY
        and opening_score <= MAX_OPENING_SIMILARITY
        and closing_score < CLOSING_REBUILD_THRESHOLD,
        full,
    )
