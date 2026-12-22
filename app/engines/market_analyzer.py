from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.ai.analysis_engine import AIAnalysisEngine
from app.financial_terms import (
    ScenarioType,
    format_percentage,
    format_price,
    format_volume,
)

log = logging.getLogger(__name__)


@dataclass
class MarketStructureAnalysis:
    trend: str
    trend_strength: float
    structure_analysis: str
    key_levels: dict[str, list[float]]
    higher_highs: bool
    higher_lows: bool
    lower_highs: bool
    lower_lows: bool


@dataclass
class PriceActionAnalysis:
    current_phase: str
    candle_analysis: str
    breakout_status: str
    recent_candles_pattern: str


@dataclass
class VolumeAnalysis:
    volume_trend: str
    anomaly_detected: bool
    delta_analysis: str
    cvd_analysis: str
    volume_zscore: float
    buy_volume: float
    sell_volume: float


@dataclass
class LiquidityAnalysis:
    key_liquidity_zones: list[dict[str, Any]]
    liquidity_sweeps: list[dict[str, Any]]
    stop_hunt_zones: list[dict[str, Any]]
    orderbook_imbalance_interpretation: str
    wall_strength: float | None
    vacuum_score: float | None


@dataclass
class DerivativesAnalysis:
    open_interest_trend: str
    funding_interpretation: str
    basis_analysis: str
    liquidation_pressure: str
    open_interest_change_pct: float
    funding_rate: float
    basis_pct: float
    liquidations_1m: float


@dataclass
class MarketContext:
    btc_correlation: str
    market_sentiment: str
    dominance_impact: str
    btc_dominance: float | None
    usdt_dominance: float | None


@dataclass
class Scenario:
    probability: float
    description: str
    conditions: list[str]
    targets: list[float]


@dataclass
class ScenariosAnalysis:
    bullish: Scenario
    bearish: Scenario
    neutral: Scenario
    most_likely: ScenarioType


@dataclass
class ComprehensiveAnalysis:
    symbol: str
    market_type: str
    timestamp: datetime
    market_structure: MarketStructureAnalysis
    price_action: PriceActionAnalysis
    volume_analysis: VolumeAnalysis
    liquidity_analysis: LiquidityAnalysis
    derivatives_analysis: DerivativesAnalysis
    market_context: MarketContext
    scenarios: ScenariosAnalysis
    invalidation_conditions: list[str]
    confidence_score: float
    data_quality: str
    limitations: list[str]
    raw_data: dict[str, Any]
    ai_analysis: dict[str, Any] | None = None


class ProfessionalMarketAnalyzer:
    """محلل أسواق احترافي متعدد الزوايا يستخدم بيانات Binance الحقيقية."""

    def __init__(
        self,
        runtime: Any,
        ai_engine: AIAnalysisEngine | None = None,
    ):
        self.runtime = runtime
        self.ai_engine = ai_engine
        self.evidence_fusion = getattr(runtime, "evidence_fusion", None)

    def _get_market_data(self, symbol: str, market: str = "combined") -> dict[str, Any]:
        """جمع بيانات السوق الشاملة من Runtime."""
        symbol = symbol.upper()
        data: dict[str, Any] = {"symbol": symbol, "market_type": market}

        # بيانات السعر الأساسية
        if market == "combined":
            spot_state = self.runtime.latest.get(("spot", symbol), {})
            futures_state = self.runtime.latest.get(("futures", symbol), {})
            state = {**spot_state, **futures_state}
            data["price"] = futures_state.get("price") or spot_state.get("price", 0)
            data["price_source"] = "futures" if futures_state.get("price") else "spot"
        else:
            state = self.runtime.latest.get((market, symbol), {})
            data["price"] = state.get("price", 0)
            data["price_source"] = market

        # بيانات التيكر 24 ساعة
        data["price_change_pct"] = state.get("price_change_pct", 0)
        data["quote_volume"] = state.get("quote_volume", 0)
        data["volume_24h"] = state.get("volume_24h", 0)

        # تدفق الأوامر
        data["delta"] = state.get("delta", 0)
        data["cvd"] = state.get("cvd", 0)
        data["volume"] = state.get("volume", 0)
        data["trade_rate"] = state.get("trade_rate", 0)
        data["buy_volume"] = state.get("buy_volume", 0)
        data["sell_volume"] = state.get("sell_volume", 0)
        data["volume_zscore"] = state.get("volume_zscore", 0)

        # المشتقات
        data["open_interest"] = state.get("open_interest", 0)
        data["open_interest_change_pct"] = state.get("open_interest_change_pct", 0)
        data["funding_rate"] = state.get("funding_rate", 0)
        data["funding_last_update"] = state.get("funding_last_update")

        # السيولة
        liquidity = state.get("liquidity", {})
        data["imbalance"] = state.get("imbalance", 0)
        data["spread_bps"] = state.get("spread_bps", 0)
        data["wall_strength"] = liquidity.get("wall_strength")
        data["wall_distance"] = liquidity.get("wall_distance")
        data["vacuum_score"] = liquidity.get("vacuum_score")
        data["orderbook_imbalance"] = state.get("orderbook_imbalance", 0)
        data["depth_imbalance"] = state.get("depth_imbalance", 0)
        data["bid_ask_ratio"] = state.get("bid_ask_ratio", 0)

        # التصفيات
        data["liquidations_1m"] = state.get("liquidations_1m", 0)
        data["liquidation_count_1m"] = state.get("liquidation_count_1m", 0)
        data["last_liquidation_time"] = state.get("last_liquidation_time")

        # الصفقات الكبيرة
        data["large_trade_count"] = state.get("large_trade_count", 0)
        data["large_trade_notional"] = state.get("large_trade_notional", 0)
        data["large_trade_buy_notional"] = state.get("large_trade_buy_notional", 0)
        data["large_trade_sell_notional"] = state.get("large_trade_sell_notional", 0)

        # العابر بين الفوري والعقود
        cross = getattr(self.runtime.spot_futures, "states", {}).get(symbol, {})
        data["basis_pct"] = cross.get("basis", {}).get("basis_pct", 0)
        data["lead_lag_evidence"] = cross.get("lead_lag", {}).get("evidence_score", 0)
        data["spot_confirmation"] = cross.get("flow", {}).get("spot_evidence_score", 0)
        data["futures_confirmation"] = cross.get("flow", {}).get("futures_evidence_score", 0)

        # هيمنة السوق
        dominance = getattr(self.runtime, "dominance_monitor", None)
        if dominance:
            diag = dominance.diagnostics()
            vals = diag.get("values", {})
            data["BTC.D"] = vals.get("BTC.D")
            data["USDT.D"] = vals.get("USDT.D")
            data["market_cap_change_24h_pct"] = vals.get("market_cap_change_24h_pct")
            data["dominance_regime"] = diag.get("regime", {}).get("label")

        # إشارات الذكاء
        intel = state.get("intelligence")
        if intel:
            data["intelligence_score"] = intel.get("score", 50)
            data["intelligence_confidence"] = intel.get("confidence", 0)
            data["intelligence_regime"] = intel.get("regime", "unknown")
            data["intelligence_summary"] = intel.get("summary", "")

        return data

    def _analyze_market_structure(self, data: dict[str, Any]) -> MarketStructureAnalysis:
        """تحليل هيكل السوق: القمم والقيعان، الاتجاه، المستويات المحورية."""
        price = data.get("price", 0)
        change_24h = data.get("price_change_pct", 0)
        intelligence = data.get("intelligence_score", 50)
        regime = data.get("intelligence_regime", "unknown")

        # تحديد الاتجاه من البيانات المتاحة
        if change_24h > 2 and intelligence > 55:
            trend = "uptrend"
            trend_strength = min(90, 50 + abs(change_24h) * 5 + (intelligence - 50))
        elif change_24h < -2 and intelligence < 45:
            trend = "downtrend"
            trend_strength = min(90, 50 + abs(change_24h) * 5 + (50 - intelligence))
        else:
            trend = "neutral"
            trend_strength = 50 - abs(change_24h) * 2

        # مستويات الدعم والمقاومة من بيانات السيولة
        support_levels = []
        resistance_levels = []

        wall_distance = data.get("wall_distance")
        if wall_distance and wall_distance > 0:
            if data.get("imbalance", 0) > 0:
                resistance_levels.append(round(price * (1 + wall_distance / 100), 4))
            else:
                support_levels.append(round(price * (1 - wall_distance / 100), 4))

        vacuum_score = data.get("vacuum_score")
        if vacuum_score and vacuum_score > 50:
            # فراغ سيولة = مستوى محتمل للانطلاق
            resistance_levels.append(round(price * 1.02, 4))
            support_levels.append(round(price * 0.98, 4))

        # مستويات افتراضية بناءً على السعر الحالي (لضمان توفر مستويات دائمًا)
        if not support_levels:
            support_levels.extend([
                round(price * 0.95, 4),
                round(price * 0.90, 4),
                round(price * 0.85, 4),
            ])
        if not resistance_levels:
            resistance_levels.extend([
                round(price * 1.05, 4),
                round(price * 1.10, 4),
                round(price * 1.15, 4),
            ])

        # مستويات من شموع البيانات المتاحة (أعلى وأدنى سعر 24س)
        high_24h = data.get("high_24h")
        low_24h = data.get("low_24h")
        if high_24h and high_24h > price:
            resistance_levels.insert(0, round(high_24h, 4))
        if low_24h and low_24h < price:
            support_levels.insert(0, round(low_24h, 4))

        # إزالة التكرارات والترتيب
        support_levels = sorted(set(support_levels), reverse=True)[:5]
        resistance_levels = sorted(set(resistance_levels))[:5]
        higher_highs = change_24h > 1 and data.get("delta", 0) > 0
        higher_lows = data.get("cvd", 0) > 0
        lower_highs = change_24h < -1 and data.get("delta", 0) < 0
        lower_lows = data.get("cvd", 0) < 0

        structure_text = (
            f"السعر عند {format_price(price)} مع تغير 24س {format_percentage(change_24h)}. "
            f"نظام السوق: {regime}. "
            f"إشارة الذكاء: {data.get('intelligence_summary', 'غير متاحة')}. "
        )
        if higher_highs and higher_lows:
            structure_text += "القمم والقيعان صاعدة - هيكل صعودي سليم."
        elif lower_highs and lower_lows:
            structure_text += "القمم والقيعان هابطة - هيكل هبوطي سليم."
        else:
            structure_text += "الهيكل مختلط أو في مرحلة انتقالية."

        return MarketStructureAnalysis(
            trend=trend,
            trend_strength=round(trend_strength, 1),
            structure_analysis=structure_text,
            key_levels={"support": support_levels, "resistance": resistance_levels},
            higher_highs=higher_highs,
            higher_lows=higher_lows,
            lower_highs=lower_highs,
            lower_lows=lower_lows,
        )

    def _analyze_price_action(self, data: dict[str, Any]) -> PriceActionAnalysis:
        """تحليل حركة السعر: المرحلة، الشموع، الاختراقات."""
        change_24h = data.get("price_change_pct", 0)
        volume_z = data.get("volume_zscore", 0)
        delta = data.get("delta", 0)
        cvd = data.get("cvd", 0)
        wall_strength = data.get("wall_strength")
        vacuum_score = data.get("vacuum_score")

        # تحديد المرحلة
        if change_24h > 3 and volume_z > 1 and delta > 0:
            phase = "markup"
        elif change_24h < -3 and volume_z > 1 and delta < 0:
            phase = "markdown"
        elif abs(change_24h) < 1.5 and volume_z < 0.5:
            phase = "accumulation" if cvd > 0 else "distribution"
        elif change_24h > 1.5 and volume_z < 0:
            phase = "reaccumulation"
        elif change_24h < -1.5 and volume_z < 0:
            phase = "redistribution"
        else:
            phase = "transition"

        # تحليل الاختراق
        if wall_strength and wall_strength > 3:
            if (data.get("imbalance", 0) > 0 and change_24h > 0) or (
                data.get("imbalance", 0) < 0 and change_24h < 0
            ):
                breakout_status = "confirmed"
            else:
                breakout_status = "testing"
        elif vacuum_score and vacuum_score > 70:
            breakout_status = "testing"
        else:
            breakout_status = "none"

        candle_text = (
            f"تغير 24س: {format_percentage(change_24h)}. "
            f"زخم الحجم: {'عالي' if volume_z > 1 else 'منخفض' if volume_z < -0.5 else 'طبيعي'}. "
            f"دلتا التدفق: {format_volume(delta)}. CVD: {format_volume(cvd)}. "
        )

        return PriceActionAnalysis(
            current_phase=phase,
            candle_analysis=candle_text,
            breakout_status=breakout_status,
            recent_candles_pattern=f"Phase: {phase}, Breakout: {breakout_status}",
        )

    def _analyze_volume(self, data: dict[str, Any]) -> VolumeAnalysis:
        """تحليل أحجام التداول: الاتجاه، الشذوذ، دلتا، CVD."""
        volume_z = data.get("volume_zscore", 0)
        delta = data.get("delta", 0)
        cvd = data.get("cvd", 0)
        buy_vol = data.get("buy_volume", 0)
        sell_vol = data.get("sell_volume", 0)
        trade_rate = data.get("trade_rate", 0)

        if volume_z > 2:
            volume_trend = "increasing"
            anomaly = True
        elif volume_z < -1:
            volume_trend = "decreasing"
            anomaly = False
        else:
            volume_trend = "stable"
            anomaly = abs(volume_z) > 1.5

        delta_text = (
            f"دلتا {format_volume(delta)} - "
            f"{'ضغط شراء قوي' if delta > 100000 else 'ضغط شراء معتدل' if delta > 0 else 'ضغط بيع معتدل' if delta > -100000 else 'ضغط بيع قوي'}"
        )

        cvd_text = (
            f"CVD تراكمي {format_volume(cvd)} - "
            f"{'تراكم شراء' if cvd > 0 else 'تراكم بيع' if cvd < 0 else 'متوازن'}"
        )

        return VolumeAnalysis(
            volume_trend=volume_trend,
            anomaly_detected=anomaly,
            delta_analysis=delta_text,
            cvd_analysis=cvd_text,
            volume_zscore=round(volume_z, 2),
            buy_volume=buy_vol,
            sell_volume=sell_vol,
        )

    def _analyze_liquidity(self, data: dict[str, Any]) -> LiquidityAnalysis:
        """تحليل السيولة: مناطق السيولة، السحب، اصطياد الوقف، دفتر الأوامر."""
        price = data.get("price", 0)
        wall_strength = data.get("wall_strength")
        wall_distance = data.get("wall_distance")
        vacuum_score = data.get("vacuum_score")
        imbalance = data.get("imbalance", 0)
        spread_bps = data.get("spread_bps", 0)
        orderbook_imbalance = data.get("orderbook_imbalance", 0)
        depth_imbalance = data.get("depth_imbalance", 0)
        bid_ask_ratio = data.get("bid_ask_ratio", 0)

        liquidity_zones = []
        sweeps = []
        stop_hunts = []

        if wall_strength and wall_strength > 2 and wall_distance:
            level_price = price * (1 + wall_distance / 100) if imbalance > 0 else price * (1 - wall_distance / 100)
            liquidity_zones.append({
                "price": round(level_price, 4),
                "type": "resistance" if imbalance > 0 else "support",
                "strength": round(wall_strength, 1),
                "distance_pct": round(wall_distance, 2),
            })

        if vacuum_score and vacuum_score > 60:
            direction = "up" if imbalance > 0 else "down"
            sweeps.append({
                "direction": direction,
                "vacuum_score": round(vacuum_score, 1),
                "target_zone": round(price * (1.015 if direction == "up" else 0.985), 4),
            })

        # كشف اصطياد الوقف من خلال اختلال دفتر الأوامر والتصفيات
        liquidations = data.get("liquidations_1m", 0)
        if liquidations > 50000 and abs(orderbook_imbalance) > 0.3:
            stop_hunts.append({
                "side": "long" if orderbook_imbalance < 0 else "short",
                "liquidation_volume": liquidations,
                "imbalance": round(orderbook_imbalance, 3),
            })

        ob_text = (
            f"اختلال دفتر الأوامر: {imbalance:+.3f}. "
            f"اختلال العمق: {depth_imbalance:+.3f}. "
            f"نسبة الطلب للعرض: {bid_ask_ratio:.2f}. "
            f"سبريد: {spread_bps:.1f} نقطة أساس. "
        )
        if wall_strength:
            ob_text += f"جدار سيولة بقوة {wall_strength:.1f} درجة Z على بعد {wall_distance:.2f}%. "
        if vacuum_score:
            ob_text += f"فراغ سيولة بدرجة {vacuum_score:.1f}. "

        return LiquidityAnalysis(
            key_liquidity_zones=liquidity_zones,
            liquidity_sweeps=sweeps,
            stop_hunt_zones=stop_hunts,
            orderbook_imbalance_interpretation=ob_text,
            wall_strength=wall_strength,
            vacuum_score=vacuum_score,
        )

    def _analyze_derivatives(self, data: dict[str, Any]) -> DerivativesAnalysis:
        """تحليل المشتقات: الفائدة المفتوحة، التمويل، الفارق، التصفيات."""
        oi_change = data.get("open_interest_change_pct", 0)
        funding = data.get("funding_rate", 0)
        basis = data.get("basis_pct", 0)
        liquidations = data.get("liquidations_1m", 0)
        oi = data.get("open_interest", 0)

        if oi_change > 2:
            oi_trend = "increasing"
        elif oi_change < -2:
            oi_trend = "decreasing"
        else:
            oi_trend = "stable"

        funding_text = (
            f"معدل التمويل: {format_percentage(funding * 100)}. "
            f"{'إيجابي - مراكز الشراء تدفع للبيع' if funding > 0.0001 else 'سلبي - مراكز البيع تدفع للشراء' if funding < -0.0001 else 'محايد'}. "
        )
        if abs(funding) > 0.005:
            funding_text += "معدل تمويل متطرف - خطر انعكاس."

        basis_text = (
            f"الفارق (Basis): {format_percentage(basis)}. "
            f"{'كونتانجو - العقود أعلى من الفوري' if basis > 0.1 else 'باكوورديشن - الفوري أعلى من العقود' if basis < -0.1 else 'محايد'}. "
        )

        liq_text = (
            f"تصفيات دقيقة: {format_volume(liquidations)}. "
            f"{'ضغط تصفيات عالي' if liquidations > 100000 else 'تصفيات معتدلة' if liquidations > 10000 else 'تصفيات منخفضة'}."
        )

        return DerivativesAnalysis(
            open_interest_trend=oi_trend,
            funding_interpretation=funding_text,
            basis_analysis=basis_text,
            liquidation_pressure=liq_text,
            open_interest_change_pct=round(oi_change, 2),
            funding_rate=round(funding * 100, 4),
            basis_pct=round(basis, 4),
            liquidations_1m=liquidations,
        )

    def _analyze_market_context(self, data: dict[str, Any]) -> MarketContext:
        """تحليل سياق السوق: علاقة BTC، معنويات، هيمنة."""
        btc_d = data.get("BTC.D")
        usdt_d = data.get("USDT.D")
        regime = data.get("dominance_regime", "غير محدد")
        intel_summary = data.get("intelligence_summary", "")
        correlation = data.get("lead_lag_evidence", 0)

        if correlation > 0.5:
            btc_corr = "العقود تقود - الفوري يتبع"
        elif correlation < -0.5:
            btc_corr = "الفوري يقود - العقود تتبع"
        else:
            btc_corr = "علاقة متبادلة غير واضحة"

        sentiment = "neutral"
        if data.get("price_change_pct", 0) > 2 and data.get("delta", 0) > 0:
            sentiment = "bullish"
        elif data.get("price_change_pct", 0) < -2 and data.get("delta", 0) < 0:
            sentiment = "bearish"

        dom_text = f"نظام الهيمنة: {regime}. "
        if btc_d is not None:
            dom_text += f"BTC.D: {btc_d:.2f}%. "
        if usdt_d is not None:
            dom_text += f"USDT.D: {usdt_d:.2f}%."

        return MarketContext(
            btc_correlation=btc_corr,
            market_sentiment=sentiment,
            dominance_impact=dom_text,
            btc_dominance=btc_d,
            usdt_dominance=usdt_d,
        )

    def _build_scenarios(
        self,
        data: dict[str, Any],
        structure: MarketStructureAnalysis,
        derivatives: DerivativesAnalysis,
        liquidity: LiquidityAnalysis,
    ) -> ScenariosAnalysis:
        """بناء السيناريوهات الثلاثة مع الاحتمالات."""
        trend = structure.trend
        trend_strength = structure.trend_strength
        oi_trend = derivatives.open_interest_trend
        funding = derivatives.funding_rate
        basis = derivatives.basis_pct
        liquidations = derivatives.liquidations_1m
        wall_strength = liquidity.wall_strength
        vacuum = liquidity.vacuum_score

        # حساب الاحتمالات
        bullish_prob = 30
        bearish_prob = 30
        neutral_prob = 40

        if trend == "uptrend":
            bullish_prob += min(30, trend_strength / 3)
            bearish_prob -= 10
        elif trend == "downtrend":
            bearish_prob += min(30, trend_strength / 3)
            bullish_prob -= 10

        if oi_trend == "increasing" and data.get("delta", 0) > 0:
            bullish_prob += 10
        elif oi_trend == "increasing" and data.get("delta", 0) < 0:
            bearish_prob += 10

        if funding > 0.01:
            bearish_prob += 10  # تمويل موجب مفرط = خطر تصحيح
        elif funding < -0.01:
            bullish_prob += 10  # تمويل سالب مفرط = ضغط شراء

        if basis > 0.5:
            bullish_prob += 5
        elif basis < -0.5:
            bearish_prob += 5

        if liquidations > 200000:
            bearish_prob += 10  # تصفيات شراء = ضغط هبوطي
        elif liquidations > 100000:
            bearish_prob += 5

        if wall_strength and wall_strength > 3:
            if data.get("imbalance", 0) > 0:
                bearish_prob += 10  # جدار مقاومة قوي
            else:
                bullish_prob += 10  # جدار دعم قوي

        if vacuum and vacuum > 70:
            bullish_prob += 5 if data.get("imbalance", 0) > 0 else 0
            bearish_prob += 5 if data.get("imbalance", 0) < 0 else 0

        # تطبيع
        total = bullish_prob + bearish_prob + neutral_prob
        bullish_prob = round(bullish_prob * 100 / total)
        bearish_prob = round(bearish_prob * 100 / total)
        neutral_prob = 100 - bullish_prob - bearish_prob

        # تحديد الأكثر احتمالاً
        probs = {"bullish": bullish_prob, "bearish": bearish_prob, "neutral": neutral_prob}
        most_likely = max(probs, key=probs.get)
        most_likely_enum = ScenarioType(most_likely)

        price = data.get("price", 0)
        supports = structure.key_levels.get("support", [])
        resistances = structure.key_levels.get("resistance", [])

        bullish_scenario = Scenario(
            probability=bullish_prob,
            description=(
                f"استمرار الاتجاه الصعودي مع كسر المقاومة عند {format_price(resistances[0]) if resistances else 'المستوى التالي'}. "
                f"دعمه تدفق أوامر موجب (Delta: {format_volume(data.get('delta', 0))}) و CVD تراكمي موجب."
            ),
            conditions=[
                f"السعر يثبت فوق {format_price(supports[0]) if supports else 'الدعم الحالي'}",
                "دلتا التدفق تبقى موجبة",
                "حجم التداول يدعم الحركة",
            ],
            targets=[round(r, 4) for r in resistances[:3]] if resistances else [round(price * 1.02, 4), round(price * 1.05, 4)],
        )

        bearish_scenario = Scenario(
            probability=bearish_prob,
            description=(
                f"تصحيح هبوطي نحو الدعم عند {format_price(supports[0]) if supports else 'المستوى التالي'}. "
                f"ضغط بيع من دلتا سالبة ({format_volume(data.get('delta', 0))}) وتصفيات محتملة."
            ),
            conditions=[
                f"كسر الدعم عند {format_price(supports[0]) if supports else 'المستوى الحالي'}",
                "دلتا التدفق تتحول سالبة",
                "زيادة في التصفيات",
            ],
            targets=[round(s, 4) for s in supports[:3]] if supports else [round(price * 0.98, 4), round(price * 0.95, 4)],
        )

        neutral_scenario = Scenario(
            probability=neutral_prob,
            description=(
                f"حركة عرضية بين {format_price(supports[0]) if supports else 'الدعم'} "
                f"و {format_price(resistances[0]) if resistances else 'المقاومة'}. "
                f"السوق ينتظر محفزاً واضحاً."
            ),
            conditions=[
                "السعر يبقى في النطاق الحالي",
                "دلتا التدفق حول الصفر",
                "حجم تداول منخفض",
            ],
            targets=[round(price, 4)],
        )

        return ScenariosAnalysis(
            bullish=bullish_scenario,
            bearish=bearish_scenario,
            neutral=neutral_scenario,
            most_likely=most_likely_enum,
        )

    def _identify_invalidation_conditions(
        self,
        data: dict[str, Any],
        scenarios: ScenariosAnalysis,
    ) -> list[str]:
        """تحديد شروط إلغاء التوقع."""
        conditions = []
        price = data.get("price", 0)
        structure = self._analyze_market_structure(data)
        supports = structure.key_levels.get("support", [])
        resistances = structure.key_levels.get("resistance", [])

        most_likely = scenarios.most_likely

        if most_likely == ScenarioType.BULLISH:
            if supports:
                conditions.append(f"كسر الدعم الرئيسي عند {format_price(supports[0])} بثقل حجم")
            conditions.append("تحول دلتا التدفق لسالبة مستمرة لأكثر من 15 دقيقة")
            conditions.append("موجة تصفيات شراء تتجاوز 500K USDT")
        elif most_likely == ScenarioType.BEARISH:
            if resistances:
                conditions.append(f"اختراق المقاومة عند {format_price(resistances[0])} مع حجم عالي")
            conditions.append("تحول دلتا التدفق لموجبة مستمرة")
            conditions.append("تمويل سالب مفرط (< -0.01%) مع ارتفاع الفائدة المفتوحة")
        else:
            conditions.append(f"خروج السعر من النطاق {format_price(supports[0]) if supports else 'الدعم'} - {format_price(resistances[0]) if resistances else 'المقاومة'} بحجم استثنائي")
            conditions.append("ظهور دلتا تدفق قوية في أي اتجاه")

        conditions.append("تغير جوهري في هيمنة BTC أو خبر سوقي رئيسي")
        return conditions

    async def analyze(
        self,
        symbol: str,
        market: str = "combined",
        use_ai: bool = True,
    ) -> ComprehensiveAnalysis:
        """تنفيذ التحليل الشامل للعملة."""
        log.info("Starting comprehensive analysis for %s (%s)", symbol, market)

        # جمع البيانات
        market_data = self._get_market_data(symbol, market)

        # التحليلات الفرعية
        structure = self._analyze_market_structure(market_data)
        price_action = self._analyze_price_action(market_data)
        volume = self._analyze_volume(market_data)
        liquidity = self._analyze_liquidity(market_data)
        derivatives = self._analyze_derivatives(market_data)
        context = self._analyze_market_context(market_data)
        scenarios = self._build_scenarios(market_data, structure, derivatives, liquidity)
        invalidation = self._identify_invalidation_conditions(market_data, scenarios)

        # تقييم الثقة
        confidence_factors = [
            structure.trend_strength,
            80 if market_data.get("volume_zscore", 0) > 1 else 50,
            80 if abs(market_data.get("delta", 0)) > 50000 else 50,
            70 if market_data.get("intelligence_confidence", 0) > 70 else 50,
            60 if liquidity.wall_strength and liquidity.wall_strength > 2 else 50,
        ]
        confidence = sum(confidence_factors) / len(confidence_factors)

        # جودة البيانات
        data_freshness = True  # يمكن تحسينها بفحص timestamps
        data_completeness = sum([
            1 if market_data.get("price") else 0,
            1 if market_data.get("delta") is not None else 0,
            1 if market_data.get("cvd") is not None else 0,
            1 if market_data.get("open_interest") else 0,
            1 if market_data.get("funding_rate") is not None else 0,
            1 if liquidity.wall_strength is not None else 0,
            1 if market_data.get("liquidations_1m") is not None else 0,
        ]) / 7

        data_quality = "high" if data_completeness > 0.8 and data_freshness else "medium" if data_completeness > 0.5 else "low"

        # قيود
        limitations = []
        if not market_data.get("price"):
            limitations.append("السعر غير متاح")
        if market_data.get("volume_zscore") is None:
            limitations.append("بيانات حجم التداول غير مكتملة")
        if liquidity.wall_strength is None:
            limitations.append("بيانات السيولة (جدران/فراغ) غير متاحة")
        if market_data.get("BTC.D") is None:
            limitations.append("بيانات هيمنة السوق غير متاحة")

        # تحليل AI اختياري
        ai_result = None
        if use_ai and self.ai_engine and self.ai_engine.config.enabled:
            try:
                ai_result = await self.ai_engine.analyze_market(symbol, market_data)
            except Exception as e:
                log.warning("AI analysis failed for %s: %s", symbol, e)
                limitations.append(f"تحليل AI غير متاح: {e}")

        return ComprehensiveAnalysis(
            symbol=symbol.upper(),
            market_type=market,
            timestamp=datetime.now(UTC),
            market_structure=structure,
            price_action=price_action,
            volume_analysis=volume,
            liquidity_analysis=liquidity,
            derivatives_analysis=derivatives,
            market_context=context,
            scenarios=scenarios,
            invalidation_conditions=invalidation,
            confidence_score=round(confidence, 1),
            data_quality=data_quality,
            limitations=limitations,
            raw_data=market_data,
            ai_analysis=ai_result,
        )

    def analyze_multiple(
        self,
        symbols: list[str],
        market: str = "combined",
        use_ai: bool = False,  # AI للنموذج الأول فقط لتوفير التكلفة
    ) -> dict[str, ComprehensiveAnalysis]:
        """تحليل عدة عملات."""
        results = {}
        for i, symbol in enumerate(symbols):
            try:
                results[symbol.upper()] = self.analyze(symbol, market, use_ai=(use_ai and i == 0))
            except Exception as e:
                log.error("Analysis failed for %s: %s", symbol, e)
                results[symbol.upper()] = None
        return results


def create_market_analyzer(runtime: Any, ai_engine: AIAnalysisEngine | None = None) -> ProfessionalMarketAnalyzer:
    return ProfessionalMarketAnalyzer(runtime, ai_engine)


__all__ = [
    "ComprehensiveAnalysis",
    "DerivativesAnalysis",
    "LiquidityAnalysis",
    "MarketContext",
    "MarketStructureAnalysis",
    "PriceActionAnalysis",
    "ProfessionalMarketAnalyzer",
    "Scenario",
    "ScenariosAnalysis",
    "VolumeAnalysis",
    "create_market_analyzer",
]