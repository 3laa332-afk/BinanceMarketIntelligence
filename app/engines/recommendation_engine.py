from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.ai.analysis_engine import AIAnalysisEngine
from app.engines.market_analyzer import ComprehensiveAnalysis, ProfessionalMarketAnalyzer
from app.financial_terms import (
    MarketType,
    RecommendationStatus,
    format_percentage,
    format_price,
    format_volume,
)

log = logging.getLogger(__name__)


class TradeDirection(StrEnum):
    LONG = "long"
    SHORT = "short"
    WAIT = "wait"

    @property
    def label_ar(self) -> str:
        return {
            TradeDirection.LONG: "شراء",
            TradeDirection.SHORT: "بيع",
            TradeDirection.WAIT: "انتظار",
        }[self]

    @property
    def label_en(self) -> str:
        return {
            TradeDirection.LONG: "Long",
            TradeDirection.SHORT: "Short",
            TradeDirection.WAIT: "Wait",
        }[self]


class Timeframe(StrEnum):
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"

    @property
    def hours(self) -> float:
        return {
            Timeframe.M5: 5/60,
            Timeframe.M15: 15/60,
            Timeframe.H1: 1,
            Timeframe.H4: 4,
            Timeframe.D1: 24,
        }[self]


@dataclass
class EntryZone:
    min_price: float
    max_price: float
    
    @property
    def mid_price(self) -> float:
        return (self.min_price + self.max_price) / 2
    
    @property
    def range_pct(self) -> float:
        if self.mid_price == 0:
            return 0
        return ((self.max_price - self.min_price) / self.mid_price) * 100


@dataclass
class TakeProfitTarget:
    level: int
    price: float
    percentage: float  # Percentage of position to close
    risk_reward_ratio: float  # R:R relative to entry


@dataclass
class TradingRecommendation:
    recommendation_id: str
    symbol: str
    market_type: MarketType
    direction: TradeDirection
    timeframe: Timeframe
    entry_zone: EntryZone
    stop_loss: float
    take_profits: list[TakeProfitTarget]
    risk_reward_ratio: float
    position_size_pct: float
    leverage: int
    rationale: str
    confidence: float
    validity_hours: int
    invalidation_conditions: list[str]
    risks: list[str]
    fees_impact_bps: float
    expected_value: float
    status: RecommendationStatus
    generated_at: datetime
    expires_at: datetime
    source_analysis: dict[str, Any] = field(default_factory=dict)
    
    # Performance tracking (filled after trade completes)
    entry_price: float | None = None
    entry_time: datetime | None = None
    exit_price: float | None = None
    exit_time: datetime | None = None
    realized_pnl: float | None = None
    realized_pnl_pct: float | None = None
    max_favorable_excursion: float | None = None
    max_adverse_excursion: float | None = None
    hit_tp_levels: list[int] = field(default_factory=list)
    hit_sl: bool = False
    final_status: RecommendationStatus = RecommendationStatus.ACTIVE


class TradingRecommendationEngine:
    """محرك توصيات التداول - يولد توصيات قابلة للتنفيذ بناءً على التحليل."""
    
    # إعدادات افتراضية
    DEFAULT_RISK_PER_TRADE = 1.0  # 1% من رأس المال
    MIN_RISK_REWARD = 1.5
    MAX_LEVERAGE_SPOT = 1
    MAX_LEVERAGE_FUTURES = 20
    DEFAULT_LEVERAGE_FUTURES = 5
    FEE_BPS_SPOT = 10  # 0.1%
    FEE_BPS_FUTURES = 4  # 0.04% (maker/taker average)
    
    def __init__(
        self,
        analyzer: ProfessionalMarketAnalyzer,
        ai_engine: AIAnalysisEngine | None = None,
    ):
        self.analyzer = analyzer
        self.ai_engine = ai_engine
        self.recommendations: dict[str, TradingRecommendation] = {}
        self.performance_history: list[TradingRecommendation] = []
    
    def _calculate_fees(self, market_type: MarketType, leverage: int = 1) -> float:
        """حساب الرسوم بالنقاط الأساسية."""
        if market_type == MarketType.SPOT:
            return self.FEE_BPS_SPOT
        return self.FEE_BPS_FUTURES * leverage
    
    def _round_price(self, price: float, symbol: str) -> float:
        """تقريب السعر حسب دقة العملة."""
        # للعملات الرئيسية، نستخدم 2-4 أرقام عشرية
        if price >= 1000:
            return round(price, 1)
        elif price >= 100:
            return round(price, 2)
        elif price >= 1:
            return round(price, 3)
        elif price >= 0.01:
            return round(price, 4)
        elif price >= 0.0001:
            return round(price, 6)
        else:
            return round(price, 8)
    
    def _find_support_resistance_levels(
        self, 
        analysis: ComprehensiveAnalysis,
        direction: TradeDirection
    ) -> tuple[list[float], list[float]]:
        """استخراج مستويات الدعم والمقاومة من التحليل."""
        supports = analysis.market_structure.key_levels.get("support", [])
        resistances = analysis.market_structure.key_levels.get("resistance", [])
        
        # إضافة مستويات من السيولة
        for zone in analysis.liquidity_analysis.key_liquidity_zones:
            if zone.get("type") == "support":
                supports.append(zone.get("price", 0))
            elif zone.get("type") == "resistance":
                resistances.append(zone.get("price", 0))
        
        # إضافة مستويات من الشارت إذا متاح
        if analysis.ai_analysis and analysis.ai_analysis.get("market_structure", {}).get("key_levels"):
            ai_levels = analysis.ai_analysis["market_structure"]["key_levels"]
            supports.extend(ai_levels.get("support", []))
            resistances.extend(ai_levels.get("resistance", []))
        
        # تنظيف وترتيب
        supports = sorted(set(round(s, 4) for s in supports if s > 0))
        resistances = sorted(set(round(r, 4) for r in resistances if r > 0))
        
        return supports, resistances
    
    def _calculate_entry_zone(
        self,
        current_price: float,
        supports: list[float],
        resistances: list[float],
        direction: TradeDirection,
        atr: float | None = None,
    ) -> EntryZone:
        """حساب منطقة الدخول المثلى."""
        if direction == TradeDirection.LONG:
            # للشراء: ندخل عند الدعم أو بالقرب من السعر الحالي إذا كان في تراجع
            relevant_supports = [s for s in supports if s < current_price]
            if relevant_supports:
                nearest_support = max(relevant_supports)
                # منطقة الدخول: بين الدعم الحالي و 1% أعلاه
                min_entry = nearest_support
                max_entry = min(current_price, nearest_support * 1.01)
            else:
                # لا يوجد دعم واضح، ندخل بالقرب من السعر الحالي
                min_entry = current_price * 0.995
                max_entry = current_price * 1.005
        elif direction == TradeDirection.SHORT:
            # للبيع: ندخل عند المقاومة أو بالقرب من السعر الحالي إذا كان في صعود
            relevant_resistances = [r for r in resistances if r > current_price]
            if relevant_resistances:
                nearest_resistance = min(relevant_resistances)
                min_entry = max(current_price, nearest_resistance * 0.99)
                max_entry = nearest_resistance
            else:
                min_entry = current_price * 0.995
                max_entry = current_price * 1.005
        else:
            min_entry = current_price * 0.995
            max_entry = current_price * 1.005
        
        return EntryZone(
            min_price=self._round_price(min_entry, ""),
            max_price=self._round_price(max_entry, ""),
        )
    
    def _calculate_stop_loss(
        self,
        entry_zone: EntryZone,
        supports: list[float],
        resistances: list[float],
        direction: TradeDirection,
        atr: float | None = None,
    ) -> float:
        """حساب وقف الخسارة بناءً على المستويات المحورية."""
        entry_mid = entry_zone.mid_price
        
        if direction == TradeDirection.LONG:
            # وقف الخسارة تحت أقرب دعم
            relevant_supports = [s for s in supports if s < entry_mid]
            if relevant_supports:
                sl = max(relevant_supports) * 0.995  # تحت الدعم بقليل
            elif atr:
                sl = entry_mid - (atr * 2)  # 2 ATR
            else:
                sl = entry_mid * 0.97  # 3% افتراضي
        elif direction == TradeDirection.SHORT:
            # وقف الخسارة فوق أقرب مقاومة
            relevant_resistances = [r for r in resistances if r > entry_mid]
            if relevant_resistances:
                sl = min(relevant_resistances) * 1.005  # فوق المقاومة بقليل
            elif atr:
                sl = entry_mid + (atr * 2)
            else:
                sl = entry_mid * 1.03
        else:
            sl = entry_mid * 0.97 if direction == TradeDirection.LONG else entry_mid * 1.03
        
        return self._round_price(sl, "")
    
    def _calculate_take_profits(
        self,
        entry_zone: EntryZone,
        stop_loss: float,
        supports: list[float],
        resistances: list[float],
        direction: TradeDirection,
    ) -> list[TakeProfitTarget]:
        """حساب أهداف جني الأرباح المتدرجة."""
        entry_mid = entry_zone.mid_price
        risk = abs(entry_mid - stop_loss)
        
        if risk == 0:
            return []
        
        targets = []
        
        if direction == TradeDirection.LONG:
            # أهداف للشراء: مستويات المقاومة التالية
            relevant_resistances = sorted([r for r in resistances if r > entry_mid])
            
            # TP1: أول مقاومة أو 1:1.5 R:R
            if relevant_resistances:
                tp1_price = relevant_resistances[0]
            else:
                tp1_price = entry_mid + (risk * 1.5)
            
            # TP2: مقاومة ثانية أو 1:2.5 R:R
            if len(relevant_resistances) > 1:
                tp2_price = relevant_resistances[1]
            else:
                tp2_price = entry_mid + (risk * 2.5)
            
            # TP3: مقاومة ثالثة أو 1:4 R:R
            if len(relevant_resistances) > 2:
                tp3_price = relevant_resistances[2]
            else:
                tp3_price = entry_mid + (risk * 4)
            
            tp_prices = [tp1_price, tp2_price, tp3_price]
            tp_percentages = [30, 40, 30]  # نسبة الإغلاق لكل هدف
            
        elif direction == TradeDirection.SHORT:
            # أهداف للبيع: مستويات الدعم التالية
            relevant_supports = sorted([s for s in supports if s < entry_mid], reverse=True)
            
            if relevant_supports:
                tp1_price = relevant_supports[0]
            else:
                tp1_price = entry_mid - (risk * 1.5)
            
            if len(relevant_supports) > 1:
                tp2_price = relevant_supports[1]
            else:
                tp2_price = entry_mid - (risk * 2.5)
            
            if len(relevant_supports) > 2:
                tp3_price = relevant_supports[2]
            else:
                tp3_price = entry_mid - (risk * 4)
            
            tp_prices = [tp1_price, tp2_price, tp3_price]
            tp_percentages = [30, 40, 30]
        else:
            return []
        
        for i, (price, pct) in enumerate(zip(tp_prices, tp_percentages), 1):
            price = self._round_price(price, "")
            rr = abs(price - entry_mid) / risk if risk > 0 else 0
            targets.append(TakeProfitTarget(
                level=i,
                price=price,
                percentage=pct,
                risk_reward_ratio=round(rr, 2),
            ))
        
        return targets
    
    def _calculate_risk_reward(
        self,
        entry_zone: EntryZone,
        stop_loss: float,
        take_profits: list[TakeProfitTarget],
    ) -> float:
        """حساب نسبة العائد للمخاطرة الموزونة."""
        if not take_profits:
            return 0.0
        
        entry_mid = entry_zone.mid_price
        risk = abs(entry_mid - stop_loss)
        
        if risk == 0:
            return 0.0
        
        # متوسط مرجح لنسب R:R
        total_pct = sum(tp.percentage for tp in take_profits)
        if total_pct == 0:
            return 0.0
        
        weighted_rr = sum(
            tp.risk_reward_ratio * (tp.percentage / total_pct)
            for tp in take_profits
        )
        
        return round(weighted_rr, 2)
    
    def _calculate_position_size(
        self,
        account_balance: float,
        risk_per_trade_pct: float,
        entry_price: float,
        stop_loss: float,
        leverage: int,
    ) -> float:
        """حساب حجم المركز كنسبة من الرصيد."""
        risk_amount = account_balance * (risk_per_trade_pct / 100)
        risk_per_unit = abs(entry_price - stop_loss)
        
        if risk_per_unit == 0:
            return 0.0
        
        position_units = risk_amount / risk_per_unit
        position_value = position_units * entry_price
        margin_required = position_value / leverage
        
        # إرجاع نسبة من الرصيد المطلوب للهامش
        return round((margin_required / account_balance) * 100, 2)
    
    def _estimate_expected_value(
        self,
        entry_zone: EntryZone,
        stop_loss: float,
        take_profits: list[TakeProfitTarget],
        win_probability: float,
        fees_bps: float,
    ) -> float:
        """تقدير القيمة المتوقعة للصفقة."""
        entry_mid = entry_zone.mid_price
        risk = abs(entry_mid - stop_loss)
        
        if risk == 0:
            return 0.0
        
        # احتمال الفوز = confidence / 100
        # احتمال الخسارة = 1 - win_probability
        
        # متوسط العائد المرجح
        avg_rr = sum(tp.risk_reward_ratio * tp.percentage for tp in take_profits) / 100
        
        # خصم الرسوم
        fees_rr = fees_bps / 10000 * 2  # دخول + خروج
        
        expected_value = (win_probability * avg_rr) - ((1 - win_probability) * 1) - fees_rr
        
        return round(expected_value, 4)
    
    def _determine_direction(
        self,
        analysis: ComprehensiveAnalysis,
    ) -> TradeDirection:
        """تحديد اتجاه التوصية بناءً على التحليل."""
        scenarios = analysis.scenarios
        most_likely = scenarios.most_likely
        
        # لا نوصي إذا كانت الثقة منخفضة
        if analysis.confidence_score < 60:
            return TradeDirection.WAIT
        
        # نحتاج احتمال واضح للسيناريو المرجح
        probs = {
            "bullish": scenarios.bullish.probability,
            "bearish": scenarios.bearish.probability,
            "neutral": scenarios.neutral.probability,
        }
        
        max_prob = max(probs.values())
        if max_prob < 45:
            return TradeDirection.WAIT
        
        if most_likely.value == "bullish" and probs["bullish"] >= 45:
            return TradeDirection.LONG
        elif most_likely.value == "bearish" and probs["bearish"] >= 45:
            return TradeDirection.SHORT
        
        return TradeDirection.WAIT
    
    def _select_timeframe(
        self,
        analysis: ComprehensiveAnalysis,
        direction: TradeDirection,
    ) -> Timeframe:
        """اختيار الإطار الزمني المناسب."""
        # للتداولات قصيرة المدى، نستخدم إطارات أقل
        # للاتجاهات القوية، إطارات أعلى
        trend_strength = analysis.market_structure.trend_strength
        
        if trend_strength >= 80:
            return Timeframe.H4
        elif trend_strength >= 60:
            return Timeframe.H1
        else:
            return Timeframe.M15
    
    def _estimate_atr(self, analysis: ComprehensiveAnalysis) -> float | None:
        """تقدير ATR من بيانات التحليل."""
        # يمكن تحسين هذا باستخدام بيانات الشارت الحقيقية
        if analysis.ai_analysis and analysis.ai_analysis.get("chart"):
            return analysis.ai_analysis["chart"].get("atr14")
        return None
    
    async def generate_recommendation(
        self,
        symbol: str,
        market_type: MarketType = MarketType.FUTURES,
        account_balance: float = 10000,
        risk_per_trade_pct: float = 1.0,
        leverage: int | None = None,
    ) -> TradingRecommendation | None:
        """توليد توصية تداول كاملة."""
        log.info("Generating recommendation for %s (%s)", symbol, market_type.value)
        
        # إجراء التحليل
        analysis = await self.analyzer.analyze(symbol, "combined", use_ai=self.ai_engine is not None)
        
        if not analysis:
            log.warning("No analysis available for %s", symbol)
            return None
        
        # تحديد الاتجاه
        direction = self._determine_direction(analysis)
        
        if direction == TradeDirection.WAIT:
            log.info("No clear signal for %s, recommendation: WAIT", symbol)
            return None
        
        # اختيار الإطار الزمني
        timeframe = self._select_timeframe(analysis, direction)
        
        # تحديد الرافعة المالية
        if leverage is None:
            if market_type == MarketType.SPOT:
                leverage = self.MAX_LEVERAGE_SPOT
            else:
                leverage = self.DEFAULT_LEVERAGE_FUTURES
        
        # الحصول على المستويات
        supports, resistances = self._find_support_resistance_levels(analysis, direction)
        current_price = analysis.raw_data.get("price", 0)
        atr = self._estimate_atr(analysis)
        
        if current_price <= 0:
            log.warning("Invalid price for %s", symbol)
            return None
        
        # حساب منطقة الدخول
        entry_zone = self._calculate_entry_zone(
            current_price, supports, resistances, direction, atr
        )
        
        # حساب وقف الخسارة
        stop_loss = self._calculate_stop_loss(
            entry_zone, supports, resistances, direction, atr
        )
        
        # التحقق من صحة وقف الخسارة
        entry_mid = entry_zone.mid_price
        risk_pct = abs(entry_mid - stop_loss) / entry_mid * 100
        
        if risk_pct > 10:  # مخاطرة أكثر من 10% عالية جداً
            log.warning("Risk too high for %s: %.2f%%", symbol, risk_pct)
            return None
        
        # حساب أهداف جني الأرباح
        take_profits = self._calculate_take_profits(
            entry_zone, stop_loss, supports, resistances, direction
        )
        
        if not take_profits:
            log.warning("No valid take profits for %s", symbol)
            return None
        
        # حساب نسبة العائد للمخاطرة
        risk_reward = self._calculate_risk_reward(entry_zone, stop_loss, take_profits)
        
        if risk_reward < self.MIN_RISK_REWARD:
            log.warning("Risk/Reward too low for %s: %.2f", symbol, risk_reward)
            return None
        
        # حساب الرسوم
        fees_bps = self._calculate_fees(market_type, leverage)
        
        # حساب حجم المركز
        position_size_pct = self._calculate_position_size(
            account_balance, risk_per_trade_pct, entry_mid, stop_loss, leverage
        )
        
        # تقدير القيمة المتوقعة
        win_prob = analysis.confidence_score / 100
        expected_value = self._estimate_expected_value(
            entry_zone, stop_loss, take_profits, win_prob, fees_bps
        )
        
        if expected_value <= 0:
            log.warning("Negative expected value for %s: %.4f", symbol, expected_value)
            return None
        
        # بناء المبررات
        rationale = self._build_rationale(analysis, direction, entry_zone, stop_loss, take_profits)
        
        # شروط الإلغاء
        invalidation = analysis.invalidation_conditions
        
        # المخاطر
        risks = self._identify_risks(analysis, direction)
        
        # إنشاء التوصية
        now = datetime.now(UTC)
        validity_hours = int(timeframe.hours * 4)  # صلاحية 4 أضعاف الإطار الزمني
        
        recommendation = TradingRecommendation(
            recommendation_id=uuid.uuid4().hex[:12],
            symbol=symbol.upper(),
            market_type=market_type,
            direction=direction,
            timeframe=timeframe,
            entry_zone=entry_zone,
            stop_loss=stop_loss,
            take_profits=take_profits,
            risk_reward_ratio=risk_reward,
            position_size_pct=position_size_pct,
            leverage=leverage,
            rationale=rationale,
            confidence=round(analysis.confidence_score, 1),
            validity_hours=validity_hours,
            invalidation_conditions=invalidation,
            risks=risks,
            fees_impact_bps=fees_bps,
            expected_value=expected_value,
            status=RecommendationStatus.ACTIVE,
            generated_at=now,
            expires_at=now + timedelta(hours=validity_hours),
            source_analysis={
                "trend": analysis.market_structure.trend,
                "trend_strength": analysis.market_structure.trend_strength,
            "scenarios": {
                "bullish": analysis.scenarios.bullish.probability,
                "bearish": analysis.scenarios.bearish.probability,
                "neutral": analysis.scenarios.neutral.probability,
            },
                "data_quality": analysis.data_quality,
            },
        )
        
        # حفظ التوصية
        self.recommendations[recommendation.recommendation_id] = recommendation
        
        log.info(
            "Generated recommendation %s for %s: %s @ %s-%s, SL: %s, R:R: %.2f",
            recommendation.recommendation_id,
            symbol,
            direction.value,
            format_price(entry_zone.min_price),
            format_price(entry_zone.max_price),
            format_price(stop_loss),
            risk_reward,
        )
        
        return recommendation
    
    def _build_rationale(
        self,
        analysis: ComprehensiveAnalysis,
        direction: TradeDirection,
        entry_zone: EntryZone,
        stop_loss: float,
        take_profits: list[TakeProfitTarget],
    ) -> str:
        """بناء المبررات النصية للتوصية."""
        parts = []
        
        # الاتجاه والهيكل
        trend_ar = "صعودي" if analysis.market_structure.trend == "uptrend" else "هبوطي" if analysis.market_structure.trend == "downtrend" else "جانبي"
        parts.append(f"الاتجاه العام: {trend_ar} (قوة {analysis.market_structure.trend_strength:.0f}/100)")
        
        # السيناريو المرجح
        scenario_ar = {"bullish": "صعودي", "bearish": "هبوطي", "neutral": "جانبي"}[analysis.scenarios.most_likely.value]
        prob = getattr(analysis.scenarios, analysis.scenarios.most_likely.value).probability
        parts.append(f"السيناريو المرجح: {scenario_ar} ({prob}%)")
        
        # دلتا التدفق
        delta = analysis.raw_data.get("delta", 0)
        if delta != 0:
            delta_dir = "شراء" if delta > 0 else "بيع"
            parts.append(f"دلتا التدفق: {format_volume(delta)} ({delta_dir})")
        
        # CVD
        cvd = analysis.raw_data.get("cvd", 0)
        if cvd != 0:
            cvd_dir = "تراكمي موجب" if cvd > 0 else "تراكمي سالب"
            parts.append(f"CVD: {format_volume(cvd)} ({cvd_dir})")
        
        # الفائدة المفتوحة
        oi_change = analysis.raw_data.get("open_interest_change_pct", 0)
        if oi_change != 0:
            oi_dir = "توسع" if oi_change > 0 else "انكماش"
            parts.append(f"الفائدة المفتوحة: {oi_dir} {format_percentage(oi_change)}")
        
        # التمويل
        funding = analysis.raw_data.get("funding_rate", 0)
        if funding != 0:
            funding_dir = "موجب" if funding > 0 else "سالب"
            parts.append(f"معدل التمويل: {funding_dir} {format_percentage(funding * 100)}")
        
        # السيولة
        if analysis.liquidity_analysis.key_liquidity_zones:
            zone = analysis.liquidity_analysis.key_liquidity_zones[0]
            parts.append(f"منطقة سيولة {zone.get('type', '')} عند {format_price(zone.get('price', 0))} (قوة {zone.get('strength', 0):.1f}σ)")
        
        # الدخول والوقف
        parts.append(f"منطقة الدخول: {format_price(entry_zone.min_price)} - {format_price(entry_zone.max_price)}")
        parts.append(f"وقف الخسارة: {format_price(stop_loss)}")
        parts.append(f"الأهداف: {', '.join(format_price(tp.price) for tp in take_profits)}")
        
        return " | ".join(parts)
    
    def _identify_risks(
        self,
        analysis: ComprehensiveAnalysis,
        direction: TradeDirection,
    ) -> list[str]:
        """تحديد المخاطر المحتملة."""
        risks = []
        
        # مخاطر البيانات
        if analysis.data_quality == "low":
            risks.append("جودة البيانات منخفضة - التوصية مبنية على معلومات غير مكتملة")
        elif analysis.data_quality == "medium":
            risks.append("بعض بيانات السوق غير متاحة أو متأخرة")
        
        # مخاطر السيناريوهات
        probs = {
            "bullish": analysis.scenarios.bullish.probability,
            "bearish": analysis.scenarios.bearish.probability,
            "neutral": analysis.scenarios.neutral.probability,
        }
        alt_prob = max(p for k, p in probs.items() if k != analysis.scenarios.most_likely.value)
        if alt_prob > 30:
            risks.append(f"احتمال سيناريو معاكس مرتفع ({alt_prob}%)")
        
        # مخاطر التمويل
        funding = analysis.raw_data.get("funding_rate", 0)
        if direction == TradeDirection.LONG and funding > 0.0005:
            risks.append("معدل تمويل موجب - تكلفة الاحتفاظ بالمركز عالية")
        elif direction == TradeDirection.SHORT and funding < -0.0005:
            risks.append("معدل تمويل سالب - تكلفة الاحتفاظ بالمركز عالية")
        
        # مخاطر الهيمنة
        btc_d = analysis.raw_data.get("BTC.D")
        if btc_d and btc_d > 60:
            risks.append("هيمنة BTC مرتفعة - مخاطر ترابط عالية مع حركة البيتكوين")
        
        # مخاطر السيولة
        if not analysis.liquidity_analysis.key_liquidity_zones:
            risks.append("عدم وجود مناطق سيولة واضحة - حركة السعر قد تكون غير متوقعة")
        
        # مخاطر التصفيات
        liquidations = analysis.raw_data.get("liquidations_1m", 0)
        if liquidations > 200000:
            risks.append("موجة تصفيات نشطة - احتمال تقلبات حادة")
        
        return risks
    
    def get_recommendation(self, recommendation_id: str) -> TradingRecommendation | None:
        return self.recommendations.get(recommendation_id)
    
    def get_active_recommendations(self) -> list[TradingRecommendation]:
        now = datetime.now(UTC)
        active = []
        for rec in self.recommendations.values():
            if rec.status == RecommendationStatus.ACTIVE and rec.expires_at > now:
                active.append(rec)
        return active
    
    def update_recommendation_performance(
        self,
        recommendation_id: str,
        current_price: float,
    ) -> TradingRecommendation | None:
        """تحديث أداء التوصية بناءً على السعر الحالي."""
        rec = self.recommendations.get(recommendation_id)
        if not rec or rec.status != RecommendationStatus.ACTIVE:
            return None
        
        # التحقق من انتهاء الصلاحية
        if datetime.now(UTC) > rec.expires_at:
            rec.status = RecommendationStatus.EXPIRED
            rec.final_status = RecommendationStatus.EXPIRED
            self._move_to_history(rec)
            return rec
        
        # التحقق من وقف الخسارة
        if rec.direction == TradeDirection.LONG and current_price <= rec.stop_loss or rec.direction == TradeDirection.SHORT and current_price >= rec.stop_loss:
            rec.status = RecommendationStatus.HIT_SL
            rec.final_status = RecommendationStatus.HIT_SL
            rec.hit_sl = True
            rec.exit_price = rec.stop_loss
            rec.exit_time = datetime.now(UTC)
            self._calculate_final_pnl(rec)
            self._move_to_history(rec)
            return rec
        
        # التحقق من أهداف جني الأرباح
        for tp in rec.take_profits:
            if tp.level not in rec.hit_tp_levels:
                if rec.direction == TradeDirection.LONG and current_price >= tp.price or rec.direction == TradeDirection.SHORT and current_price <= tp.price:
                    rec.hit_tp_levels.append(tp.level)
                    rec.status = RecommendationStatus.PARTIAL
        
        # التحقق من تحقيق جميع الأهداف
        if len(rec.hit_tp_levels) == len(rec.take_profits):
            rec.status = RecommendationStatus.HIT_TP
            rec.final_status = RecommendationStatus.HIT_TP
            rec.exit_price = rec.take_profits[-1].price
            rec.exit_time = datetime.now(UTC)
            self._calculate_final_pnl(rec)
            self._move_to_history(rec)
        
        return rec
    
    def _calculate_final_pnl(self, rec: TradingRecommendation) -> None:
        """حساب الربح/الخسارة النهائي."""
        if not rec.entry_price or not rec.exit_price:
            return
        
        if rec.direction == TradeDirection.LONG:
            pnl_pct = (rec.exit_price - rec.entry_price) / rec.entry_price * 100
        else:
            pnl_pct = (rec.entry_price - rec.exit_price) / rec.entry_price * 100
        
        # خصم الرسوم
        pnl_pct -= (rec.fees_impact_bps / 10000) * 100 * 2  # دخول + خروج
        
        rec.realized_pnl_pct = round(pnl_pct, 2)
        
        # تقدير PnL المطلق (يتطلب حجم المركز الفعلي)
        # هنا نحسب كنسبة فقط
    
    def _move_to_history(self, rec: TradingRecommendation) -> None:
        self.performance_history.append(rec)
        if rec.recommendation_id in self.recommendations:
            del self.recommendations[rec.recommendation_id]
    
    def get_performance_stats(self) -> dict[str, Any]:
        """إحصائيات أداء التوصيات."""
        if not self.performance_history:
            return {
                "total": 0,
                "win_rate": 0,
                "avg_win": 0,
                "avg_loss": 0,
                "profit_factor": 0,
                "expectancy": 0,
            }
        
        wins = [r for r in self.performance_history if r.realized_pnl_pct and r.realized_pnl_pct > 0]
        losses = [r for r in self.performance_history if r.realized_pnl_pct and r.realized_pnl_pct < 0]
        
        total = len(self.performance_history)
        win_count = len(wins)
        loss_count = len(losses)
        
        win_rate = (win_count / total * 100) if total > 0 else 0
        avg_win = sum(r.realized_pnl_pct for r in wins) / win_count if win_count > 0 else 0
        avg_loss = sum(r.realized_pnl_pct for r in losses) / loss_count if loss_count > 0 else 0
        
        gross_profit = sum(r.realized_pnl_pct for r in wins)
        gross_loss = abs(sum(r.realized_pnl_pct for r in losses))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0
        
        expectancy = (win_rate / 100 * avg_win) + ((1 - win_rate / 100) * avg_loss)
        
        return {
            "total": total,
            "wins": win_count,
            "losses": loss_count,
            "win_rate": round(win_rate, 1),
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "profit_factor": round(profit_factor, 2),
            "expectancy": round(expectancy, 4),
        }


def create_recommendation_engine(
    analyzer: ProfessionalMarketAnalyzer,
    ai_engine: AIAnalysisEngine | None = None,
) -> TradingRecommendationEngine:
    return TradingRecommendationEngine(analyzer, ai_engine)


__all__ = [
    "EntryZone",
    "TakeProfitTarget",
    "Timeframe",
    "TradeDirection",
    "TradingRecommendation",
    "TradingRecommendationEngine",
    "create_recommendation_engine",
]