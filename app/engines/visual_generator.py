from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.engines.market_analyzer import ComprehensiveAnalysis
from app.engines.recommendation_engine import TradingRecommendation
from app.financial_terms import (
    FinancialTerm,
    MarketType,
    format_percentage,
    format_price,
    format_ratio,
    format_volume,
    term,
)

log = logging.getLogger(__name__)


class ChartType(StrEnum):
    PRICE_ACTION = "price_action"
    VOLUME_PROFILE = "volume_profile"
    ORDER_FLOW = "order_flow"
    LIQUIDITY_MAP = "liquidity_map"
    CVD = "cvd"
    FUNDING_RATE = "funding_rate"
    OPEN_INTEREST = "open_interest"
    LIQUIDATION_HEATMAP = "liquidation_heatmap"
    CORRELATION = "correlation"
    SCENARIO_TREE = "scenario_tree"


class VisualStyle(StrEnum):
    PROFESSIONAL = "professional"
    DARK = "dark"
    LIGHT = "light"
    TELEGRAM = "telegram"
    SQUARE = "square"


@dataclass
class ChartConfig:
    chart_type: ChartType
    title: str
    title_ar: str
    data_series: list[dict[str, Any]]
    annotations: list[dict[str, Any]] = field(default_factory=list)
    key_levels: list[dict[str, Any]] = field(default_factory=list)
    style: VisualStyle = VisualStyle.PROFESSIONAL
    width: int = 1200
    height: int = 800
    show_grid: bool = True
    show_legend: bool = True
    locale: str = "ar"


@dataclass
class VisualAnalysis:
    visual_id: str
    symbol: str
    market_type: MarketType
    charts: list[ChartConfig]
    infographics: list[dict[str, Any]] = field(default_factory=list)
    summary_cards: list[dict[str, Any]] = field(default_factory=list)
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    source_analysis_id: str | None = None


class VisualAnalysisGenerator:
    """مولد التحليلات البصرية - ينتج رسوم بيانية وإنفوجرافيك للنشر."""
    
    # ألوان احترافية
    COLORS = {
        "bullish": "#00C851",
        "bearish": "#FF4444",
        "neutral": "#FFBB33",
        "support": "#00C851",
        "resistance": "#FF4444",
        "volume_up": "#00C851",
        "volume_down": "#FF4444",
        "cvd_positive": "#00C851",
        "cvd_negative": "#FF4444",
        "funding_positive": "#FF4444",
        "funding_negative": "#00C851",
        "grid": "#E0E0E0",
        "background": "#FFFFFF",
        "text": "#212121",
        "text_secondary": "#757575",
    }
    
    COLORS_DARK = {
        "bullish": "#00E676",
        "bearish": "#FF5252",
        "neutral": "#FFD600",
        "support": "#00E676",
        "resistance": "#FF5252",
        "volume_up": "#00E676",
        "volume_down": "#FF5252",
        "cvd_positive": "#00E676",
        "cvd_negative": "#FF5252",
        "funding_positive": "#FF5252",
        "funding_negative": "#00E676",
        "grid": "#333333",
        "background": "#121212",
        "text": "#FFFFFF",
        "text_secondary": "#B0B0B0",
    }
    
    def __init__(self, style: VisualStyle = VisualStyle.PROFESSIONAL):
        self.style = style
        self.colors = self.COLORS_DARK if style == VisualStyle.DARK else self.COLORS
        self.visuals: dict[str, VisualAnalysis] = {}
    
    def _get_colors(self) -> dict[str, str]:
        return self.COLORS_DARK if self.style == VisualStyle.DARK else self.COLORS
    
    def create_price_action_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """رسم بياني لحركة السعر مع المستويات."""
        price = analysis.raw_data.get("price", 0)
        supports = analysis.market_structure.key_levels.get("support", [])
        resistances = analysis.market_structure.key_levels.get("resistance", [])
        
        # بيانات الشموع (مبسطة - في الواقع تأتي من جامع البيانات)
        candles = analysis.raw_data.get("candles_1h", [])
        if not candles:
            # بيانات وهمية للعرض
            candles = [
                {"time": i, "open": price * 0.99, "high": price * 1.01, "low": price * 0.98, "close": price}
                for i in range(50)
            ]
        
        data_series = [
            {
                "type": "candlestick",
                "name": "السعر",
                "data": candles,
            }
        ]
        
        annotations = []
        key_levels = []
        
        # إضافة خطوط الدعم
        for i, level in enumerate(supports[:3]):
            key_levels.append({
                "price": level,
                "type": "support",
                "label": f"دعم {i+1}: {format_price(level)}",
                "color": self.colors["support"],
                "dash": "dash",
            })
            annotations.append({
                "type": "line",
                "price": level,
                "color": self.colors["support"],
                "dash": "dash",
                "label": f"دعم {i+1}",
            })
        
        # إضافة خطوط المقاومة
        for i, level in enumerate(resistances[:3]):
            key_levels.append({
                "price": level,
                "type": "resistance",
                "label": f"مقاومة {i+1}: {format_price(level)}",
                "color": self.colors["resistance"],
                "dash": "dash",
            })
            annotations.append({
                "type": "line",
                "price": level,
                "color": self.colors["resistance"],
                "dash": "dash",
                "label": f"مقاومة {i+1}",
            })
        
        # مناطق السيولة
        for zone in analysis.liquidity_analysis.key_liquidity_zones[:3]:
            ztype = zone.get("type", "support")
            key_levels.append({
                "price": zone.get("price", 0),
                "type": f"liquidity_{ztype}",
                "label": f"سيولة {ztype}: {format_price(zone.get('price', 0))} ({zone.get('strength', 0):.1f}σ)",
                "color": self.colors["support"] if ztype == "support" else self.colors["resistance"],
                "dash": "dot",
            })
        
        trend_ar = {
            "uptrend": "صاعد",
            "downtrend": "هابط",
            "neutral": "جانبي",
        }[analysis.market_structure.trend]
        
        return ChartConfig(
            chart_type=ChartType.PRICE_ACTION,
            title=f"{symbol} Price Action - {trend_ar} Structure",
            title_ar=f"{symbol} - حركة السعر (هيكل {trend_ar})",
            data_series=data_series,
            annotations=annotations,
            key_levels=key_levels,
            style=self.style,
        )
    
    def create_volume_profile_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """ملف أحجام التداول."""
        # بيانات الحجم (مبسطة)
        vp_data = analysis.raw_data.get("volume_profile", [])
        if not vp_data:
            vp_data = [
                {"price": analysis.raw_data.get("price", 0) * (1 + (i - 10) * 0.005), "volume": 1000 - i * 50}
                for i in range(20)
            ]
        
        poc_price = analysis.raw_data.get("poc_price", analysis.raw_data.get("price", 0))
        vah = analysis.raw_data.get("vah", poc_price * 1.01)
        val = analysis.raw_data.get("val", poc_price * 0.99)
        
        data_series = [
            {
                "type": "horizontal_bar",
                "name": term(FinancialTerm.VOLUME_PROFILE).split("(")[0].strip(),
                "data": vp_data,
                "orientation": "horizontal",
            }
        ]
        
        key_levels = [
            {
                "price": poc_price,
                "type": "poc",
                "label": f"POC: {format_price(poc_price)}",
                "color": self.colors["neutral"],
            },
            {
                "price": vah,
                "type": "vah",
                "label": f"VAH: {format_price(vah)}",
                "color": self.colors["resistance"],
            },
            {
                "price": val,
                "type": "val",
                "label": f"VAL: {format_price(val)}",
                "color": self.colors["support"],
            },
        ]
        
        return ChartConfig(
            chart_type=ChartType.VOLUME_PROFILE,
            title=f"{symbol} Volume Profile",
            title_ar=f"{symbol} - {term(FinancialTerm.VOLUME_PROFILE)}",
            data_series=data_series,
            key_levels=key_levels,
            style=self.style,
        )
    
    def create_cvd_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """رسم بياني للتدفق التراكمي (CVD)."""
        cvd = analysis.raw_data.get("cvd", 0)
        delta = analysis.raw_data.get("delta", 0)
        
        # بيانات CVD التاريخية (مبسطة)
        cvd_history = analysis.raw_data.get("cvd_history", [])
        if not cvd_history:
            cvd_history = [
                {"time": i, "cvd": cvd * (i / 50) + (delta * i / 100)}
                for i in range(50)
            ]
        
        data_series = [
            {
                "type": "line",
                "name": term(FinancialTerm.CVD).split("(")[0].strip(),
                "data": cvd_history,
                "color": self.colors["cvd_positive"] if cvd > 0 else self.colors["cvd_negative"],
                "fill": True,
            }
        ]
        
        annotations = []
        if cvd > 0:
            annotations.append({
                "type": "text",
                "text": f"تراكم: {format_volume(cvd)}",
                "color": self.colors["cvd_positive"],
            })
        else:
            annotations.append({
                "type": "text",
                "text": f"توزيع: {format_volume(abs(cvd))}",
                "color": self.colors["cvd_negative"],
            })
        
        return ChartConfig(
            chart_type=ChartType.CVD,
            title=f"{symbol} Cumulative Volume Delta",
            title_ar=f"{symbol} - {term(FinancialTerm.CVD)}",
            data_series=data_series,
            annotations=annotations,
            style=self.style,
        )
    
    def create_funding_rate_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """مخطط معدل التمويل."""
        funding = analysis.raw_data.get("funding_rate", 0)
        funding_history = analysis.raw_data.get("funding_history", [])
        
        if not funding_history:
            funding_history = [
                {"time": i, "rate": funding * 0.8 + funding * 0.2 * (i / 10)}
                for i in range(20)
            ]
        
        data_series = [
            {
                "type": "bar",
                "name": term(FinancialTerm.FUNDING_RATE).split("(")[0].strip(),
                "data": funding_history,
                "color": self.colors["funding_positive"] if funding > 0 else self.colors["funding_negative"],
            }
        ]
        
        # خط الصفر
        annotations = [
            {
                "type": "line",
                "price": 0,
                "color": self.colors["text_secondary"],
                "dash": "solid",
            }
        ]
        
        funding_state = "موجب (مراكز الشراء تدفع)" if funding > 0 else "سالب (مراكز البيع تدفع)"
        
        return ChartConfig(
            chart_type=ChartType.FUNDING_RATE,
            title=f"{symbol} Funding Rate - {funding_state}",
            title_ar=f"{symbol} - {term(FinancialTerm.FUNDING_RATE)}: {funding_state}",
            data_series=data_series,
            annotations=annotations,
            style=self.style,
        )
    
    def create_open_interest_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """مخطط الفائدة المفتوحة."""
        oi = analysis.raw_data.get("open_interest", 0)
        oi_change = analysis.raw_data.get("open_interest_change_pct", 0)
        oi_history = analysis.raw_data.get("oi_history", [])
        
        if not oi_history:
            oi_history = [
                {"time": i, "oi": oi * (0.9 + i * 0.002)}
                for i in range(20)
            ]
        
        data_series = [
            {
                "type": "line",
                "name": term(FinancialTerm.OPEN_INTEREST).split("(")[0].strip(),
                "data": oi_history,
                "color": self.colors["bullish"] if oi_change > 0 else self.colors["bearish"],
            }
        ]
        
        oi_state = "توسع" if oi_change > 0 else "انكماش"
        
        return ChartConfig(
            chart_type=ChartType.OPEN_INTEREST,
            title=f"{symbol} Open Interest - {oi_state} {format_percentage(oi_change)}",
            title_ar=f"{symbol} - {term(FinancialTerm.OPEN_INTEREST)}: {oi_state} {format_percentage(oi_change)}",
            data_series=data_series,
            style=self.style,
        )
    
    def create_liquidity_heatmap(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """خريطة حرارية للسيولة."""
        zones = analysis.liquidity_analysis.key_liquidity_zones
        
        heatmap_data = []
        for zone in zones:
            heatmap_data.append({
                "price": zone.get("price", 0),
                "strength": zone.get("strength", 0),
                "type": zone.get("type", "support"),
                "volume": zone.get("volume", 0),
            })
        
        data_series = [
            {
                "type": "scatter",
                "name": term(FinancialTerm.LIQUIDITY).split("(")[0].strip(),
                "data": heatmap_data,
                "marker_size": "strength",
                "marker_color": "type",
            }
        ]
        
        key_levels = []
        for zone in zones[:5]:
            ztype = zone.get("type", "support")
            key_levels.append({
                "price": zone.get("price", 0),
                "type": f"liquidity_{ztype}",
                "label": f"سيولة {ztype}: {format_price(zone.get('price', 0))} (قوة {zone.get('strength', 0):.1f}σ)",
                "color": self.colors["support"] if ztype == "support" else self.colors["resistance"],
            })
        
        return ChartConfig(
            chart_type=ChartType.LIQUIDITY_MAP,
            title=f"{symbol} Liquidity Map",
            title_ar=f"{symbol} - {term(FinancialTerm.LIQUIDITY)} خريطة",
            data_series=data_series,
            key_levels=key_levels,
            style=self.style,
        )
    
    def create_scenario_tree(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """شجرة السيناريوهات."""
        scenarios = analysis.scenarios
        
        # بناء بيانات الشجرة
        tree_data = {
            "name": symbol,
            "children": [
                {
                    "name": f"صعودي ({scenarios.bullish.probability}%)",
                    "probability": scenarios.bullish.probability,
                    "targets": scenarios.bullish.targets[:3],
                    "color": self.colors["bullish"],
                },
                {
                    "name": f"جانبي ({scenarios.neutral.probability}%)",
                    "probability": scenarios.neutral.probability,
                    "targets": scenarios.neutral.targets[:3],
                    "color": self.colors["neutral"],
                },
                {
                    "name": f"هبوطي ({scenarios.bearish.probability}%)",
                    "probability": scenarios.bearish.probability,
                    "targets": scenarios.bearish.targets[:3],
                    "color": self.colors["bearish"],
                },
            ],
        }
        
        most_likely_ar = {
            "bullish": "صعودي",
            "bearish": "هبوطي",
            "neutral": "جانبي",
        }[scenarios.most_likely.value]
        
        data_series = [
            {
                "type": "tree",
                "name": "Scenario Tree",
                "data": [tree_data],
            }
        ]
        
        return ChartConfig(
            chart_type=ChartType.SCENARIO_TREE,
            title=f"{symbol} Scenario Analysis - Most Likely: {most_likely_ar}",
            title_ar=f"{symbol} - تحليل السيناريوهات (الأرجح: {most_likely_ar})",
            data_series=data_series,
            style=self.style,
        )
    
    def create_order_flow_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """رسم تدفق الأوامر."""
        delta = analysis.raw_data.get("delta", 0)
        imbalance = analysis.raw_data.get("imbalance", 0)
        buy_vol = analysis.raw_data.get("buy_volume", 0)
        sell_vol = analysis.raw_data.get("sell_volume", 0)
        
        data_series = [
            {
                "type": "bar",
                "name": "شراء عدواني",
                "data": [{"time": "Current", "volume": buy_vol}],
                "color": self.colors["bullish"],
            },
            {
                "type": "bar",
                "name": "بيع عدواني",
                "data": [{"time": "Current", "volume": sell_vol}],
                "color": self.colors["bearish"],
            },
        ]
        
        annotations = [
            {
                "type": "text",
                "text": f"Delta: {format_volume(delta)} | Imbalance: {imbalance:+.2%}",
                "color": self.colors["bullish"] if delta > 0 else self.colors["bearish"],
            }
        ]
        
        return ChartConfig(
            chart_type=ChartType.ORDER_FLOW,
            title=f"{symbol} Order Flow Analysis",
            title_ar=f"{symbol} - {term(FinancialTerm.ORDER_FLOW)}",
            data_series=data_series,
            annotations=annotations,
            style=self.style,
        )
    
    def create_liquidation_heatmap(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """خريطة حرارية للتصفيات."""
        liq_long = analysis.raw_data.get("liquidations_long_1h", 0)
        liq_short = analysis.raw_data.get("liquidations_short_1h", 0)
        liq_clusters = analysis.raw_data.get("liquidation_clusters", [])
        
        if not liq_clusters:
            price = analysis.raw_data.get("price", 0)
            liq_clusters = [
                {"price": price * 0.98, "longs": liq_long * 0.3, "shorts": 0},
                {"price": price * 0.96, "longs": liq_long * 0.5, "shorts": 0},
                {"price": price * 1.02, "longs": 0, "shorts": liq_short * 0.3},
                {"price": price * 1.04, "longs": 0, "shorts": liq_short * 0.5},
            ]
        
        data_series = [
            {
                "type": "heatmap",
                "name": term(FinancialTerm.LIQUIDATION).split("(")[0].strip(),
                "data": liq_clusters,
            }
        ]
        
        return ChartConfig(
            chart_type=ChartType.LIQUIDATION_HEATMAP,
            title=f"{symbol} Liquidation Clusters",
            title_ar=f"{symbol} - تكتلات {term(FinancialTerm.LIQUIDATION)}",
            data_series=data_series,
            style=self.style,
        )
    
    def create_correlation_chart(
        self,
        analysis: ComprehensiveAnalysis,
        symbol: str,
    ) -> ChartConfig:
        """مخطط الارتباطات."""
        btc_corr = analysis.market_context.btc_correlation
        market_sentiment = analysis.market_context.market_sentiment
        dominance_impact = analysis.market_context.dominance_impact
        
        # Parse correlation value
        try:
            btc_corr_val = float(btc_corr.replace('%', '').replace('+', '')) / 100
        except:
            btc_corr_val = 0.5
        
        corr_data = [
            {"asset": "BTC", "correlation": btc_corr_val, "label": btc_corr},
            {"asset": "Market Sentiment", "correlation": 0.5, "label": market_sentiment},
            {"asset": "Dominance Impact", "correlation": 0.3, "label": dominance_impact},
        ]
        
        data_series = [
            {
                "type": "bar",
                "name": "الارتباط",
                "data": corr_data,
                "color": "correlation",
            }
        ]
        
        return ChartConfig(
            chart_type=ChartType.CORRELATION,
            title=f"{symbol} Market Correlations",
            title_ar=f"{symbol} - ارتباطات السوق",
            data_series=data_series,
            style=self.style,
        )
    
    def generate_summary_cards(
        self,
        analysis: ComprehensiveAnalysis,
        recommendation: TradingRecommendation | None = None,
    ) -> list[dict[str, Any]]:
        """بطاقات ملخص سريعة."""
        cards = []
        
        # بطاقة السعر والاتجاه
        trend_ar = {
            "uptrend": "صاعد",
            "downtrend": "هابط",
            "neutral": "جانبي",
        }[analysis.market_structure.trend]
        
        cards.append({
            "type": "metric_card",
            "title": term(FinancialTerm.MARKET_TREND).split("(")[0].strip(),
            "value": trend_ar,
            "subtitle": f"قوة {analysis.market_structure.trend_strength:.0f}/100",
            "color": self.colors["bullish"] if analysis.market_structure.trend == "uptrend" else
                   self.colors["bearish"] if analysis.market_structure.trend == "downtrend" else
                   self.colors["neutral"],
            "icon": "trending_up" if analysis.market_structure.trend == "uptrend" else
                   "trending_down" if analysis.market_structure.trend == "downtrend" else
                   "trending_flat",
        })
        
        # بطاقة الثقة
        cards.append({
            "type": "metric_card",
            "title": term(FinancialTerm.CONFIDENCE).split("(")[0].strip(),
            "value": f"{analysis.confidence_score:.0f}%",
            "subtitle": analysis.data_quality,
            "color": self.colors["bullish"] if analysis.confidence_score >= 80 else
                   self.colors["neutral"] if analysis.confidence_score >= 60 else
                   self.colors["bearish"],
            "icon": "check_circle" if analysis.confidence_score >= 80 else
                   "warning" if analysis.confidence_score >= 60 else
                   "error",
        })
        
        # بطاقة السيناريو الأرجح
        most_likely = analysis.scenarios.most_likely.value
        most_likely_ar = {"bullish": "صعودي", "bearish": "هبوطي", "neutral": "جانبي"}[most_likely]
        prob = getattr(analysis.scenarios, most_likely).probability
        
        cards.append({
            "type": "metric_card",
            "title": "السيناريو الأرجح",
            "value": most_likely_ar,
            "subtitle": f"احتمال {prob}%",
            "color": self.colors["bullish"] if most_likely == "bullish" else
                   self.colors["bearish"] if most_likely == "bearish" else
                   self.colors["neutral"],
            "icon": "arrow_forward",
        })
        
        # بطاقة السعر الحالي
        cards.append({
            "type": "metric_card",
            "title": "السعر الحالي",
            "value": format_price(analysis.raw_data.get("price", 0)),
            "subtitle": f"24h: {format_percentage(analysis.raw_data.get('price_change_pct', 0))}",
            "color": self.colors["bullish"] if analysis.raw_data.get("price_change_pct", 0) > 0 else
                   self.colors["bearish"],
            "icon": "attach_money",
        })
        
        # بطاقة الحجم
        cards.append({
            "type": "metric_card",
            "title": term(FinancialTerm.VOLUME_PROFILE).split("(")[0].strip(),
            "value": format_volume(analysis.raw_data.get("quote_volume", 0)),
            "subtitle": f"تغير 24h: {format_percentage(analysis.raw_data.get('volume_change_pct', 0))}",
            "color": self.colors["neutral"],
            "icon": "show_chart",
        })
        
        # بطاقة التمويل (للعقود الآجلة)
        funding = analysis.raw_data.get("funding_rate", 0)
        if funding != 0:
            cards.append({
                "type": "metric_card",
                "title": term(FinancialTerm.FUNDING_RATE).split("(")[0].strip(),
                "value": format_percentage(funding * 100),
                "subtitle": "موجب" if funding > 0 else "سالب",
                "color": self.colors["funding_positive"] if funding > 0 else self.colors["funding_negative"],
                "icon": "swap_horiz",
            })
        
        # بطاقات التوصية إذا وجدت
        if recommendation:
            cards.append({
                "type": "recommendation_card",
                "title": f"توصية: {recommendation.direction.value.upper()}",
                "value": f"دخول: {format_price(recommendation.entry_zone.min_price)} - {format_price(recommendation.entry_zone.max_price)}",
                "subtitle": f"SL: {format_price(recommendation.stop_loss)} | R:R {recommendation.risk_reward_ratio:.2f}",
                "color": self.colors["bullish"] if recommendation.direction.value == "long" else self.colors["bearish"],
                "icon": "flag",
            })
        
        return cards
    
    def generate_infographics(
        self,
        analysis: ComprehensiveAnalysis,
        recommendation: TradingRecommendation | None = None,
    ) -> list[dict[str, Any]]:
        """إنفوجرافيك للنشر."""
        infographics = []
        
        # إنفوجرافيك المستويات المحورية
        key_levels = []
        for level in analysis.market_structure.key_levels.get("support", [])[:3]:
            key_levels.append({"price": format_price(level), "type": "دعم", "color": self.colors["support"]})
        for level in analysis.market_structure.key_levels.get("resistance", [])[:3]:
            key_levels.append({"price": format_price(level), "type": "مقاومة", "color": self.colors["resistance"]})
        
        infographics.append({
            "type": "key_levels",
            "title": "المستويات المحورية",
            "title_ar": "المستويات السعرية المحورية",
            "data": key_levels,
            "layout": "vertical_list",
        })
        
        # إنفوجرافيك السيناريوهات
        scenarios_data = [
            {"scenario": "صعودي", "probability": analysis.scenarios.bullish.probability, "targets": [format_price(t) for t in analysis.scenarios.bullish.targets[:3]], "color": self.colors["bullish"]},
            {"scenario": "جانبي", "probability": analysis.scenarios.neutral.probability, "targets": [format_price(t) for t in analysis.scenarios.neutral.targets[:3]], "color": self.colors["neutral"]},
            {"scenario": "هبوطي", "probability": analysis.scenarios.bearish.probability, "targets": [format_price(t) for t in analysis.scenarios.bearish.targets[:3]], "color": self.colors["bearish"]},
        ]
        
        infographics.append({
            "type": "scenarios",
            "title": "تحليل السيناريوهات",
            "title_ar": "السيناريوهات المحتملة",
            "data": scenarios_data,
            "most_likely": analysis.scenarios.most_likely.value,
            "layout": "cards",
        })
        
        # إنفوجرافيك شروط الإلغاء
        if analysis.invalidation_conditions:
            infographics.append({
                "type": "invalidation",
                "title": "شروط إلغاء التوقع",
                "title_ar": term(FinancialTerm.INVALIDATION).split("(")[0].strip(),
                "data": [{"condition": c, "priority": i+1} for i, c in enumerate(analysis.invalidation_conditions[:4])],
                "layout": "numbered_list",
            })
        
        # إنفوجرافيك التوصية
        if recommendation:
            tp_data = [{"level": f"TP{tp.level}", "price": format_price(tp.price), "pct": f"{tp.percentage}%", "rr": f"{tp.risk_reward_ratio:.2f}"} for tp in recommendation.take_profits]
            
            infographics.append({
                "type": "trade_setup",
                "title": f"إعداد تداول {recommendation.direction.value.upper()}",
                "title_ar": f"إعداد تداول {recommendation.direction.label_ar}",
                "data": {
                    "entry": f"{format_price(recommendation.entry_zone.min_price)} - {format_price(recommendation.entry_zone.max_price)}",
                    "stop_loss": format_price(recommendation.stop_loss),
                    "take_profits": tp_data,
                    "risk_reward": format_ratio(recommendation.risk_reward_ratio),
                    "position_size": f"{recommendation.position_size_pct:.1f}%",
                    "leverage": f"{recommendation.leverage}x",
                    "confidence": f"{recommendation.confidence:.0f}%",
                    "validity": f"{recommendation.validity_hours} ساعة",
                },
                "layout": "trade_card",
            })
        
        return infographics
    
    def generate_visual_analysis(
        self,
        analysis: ComprehensiveAnalysis,
        recommendation: TradingRecommendation | None = None,
        chart_types: list[ChartType] | None = None,
    ) -> VisualAnalysis:
        """توليد تحليل بصري كامل."""
        log.info("Generating visual analysis for %s", analysis.symbol)
        
        if chart_types is None:
            chart_types = [
                ChartType.PRICE_ACTION,
                ChartType.VOLUME_PROFILE,
                ChartType.CVD,
                ChartType.FUNDING_RATE,
                ChartType.OPEN_INTEREST,
                ChartType.LIQUIDITY_MAP,
                ChartType.SCENARIO_TREE,
                ChartType.ORDER_FLOW,
                ChartType.LIQUIDATION_HEATMAP,
                ChartType.CORRELATION,
            ]
        
        visual_id = uuid.uuid4().hex[:12]
        charts = []
        
        chart_generators = {
            ChartType.PRICE_ACTION: self.create_price_action_chart,
            ChartType.VOLUME_PROFILE: self.create_volume_profile_chart,
            ChartType.CVD: self.create_cvd_chart,
            ChartType.FUNDING_RATE: self.create_funding_rate_chart,
            ChartType.OPEN_INTEREST: self.create_open_interest_chart,
            ChartType.LIQUIDITY_MAP: self.create_liquidity_heatmap,
            ChartType.SCENARIO_TREE: self.create_scenario_tree,
            ChartType.ORDER_FLOW: self.create_order_flow_chart,
            ChartType.LIQUIDATION_HEATMAP: self.create_liquidation_heatmap,
            ChartType.CORRELATION: self.create_correlation_chart,
        }
        
        for ct in chart_types:
            generator = chart_generators.get(ct)
            if generator:
                try:
                    charts.append(generator(analysis, analysis.symbol))
                except Exception as e:
                    log.warning("Failed to generate chart %s: %s", ct.value, e)
        
        infographics = self.generate_infographics(analysis, recommendation)
        summary_cards = self.generate_summary_cards(analysis, recommendation)
        
        visual = VisualAnalysis(
            visual_id=visual_id,
            symbol=analysis.symbol,
            market_type=analysis.market_type,
            charts=charts,
            infographics=infographics,
            summary_cards=summary_cards,
            source_analysis_id=analysis.analysis_id if hasattr(analysis, 'analysis_id') else None,
        )
        
        self.visuals[visual_id] = visual
        log.info("Generated visual analysis %s with %d charts, %d infographics, %d cards", 
                 visual_id, len(charts), len(infographics), len(summary_cards))
        
        return visual
    
    def get_visual(self, visual_id: str) -> VisualAnalysis | None:
        return self.visuals.get(visual_id)
    
    def export_chart_config(self, chart: ChartConfig) -> dict[str, Any]:
        """تصدير إعداد الرسم البياني كـ JSON للمكتبات الخارجية (Chart.js, ApexCharts, etc.)."""
        return {
            "type": chart.chart_type.value,
            "title": chart.title,
            "title_ar": chart.title_ar,
            "data": chart.data_series,
            "annotations": chart.annotations,
            "key_levels": chart.key_levels,
            "style": {
                "theme": chart.style.value,
                "colors": self._get_colors(),
                "width": chart.width,
                "height": chart.height,
                "show_grid": chart.show_grid,
                "show_legend": chart.show_legend,
            },
            "locale": chart.locale,
        }
    
    def export_for_telegram(self, visual: VisualAnalysis) -> list[dict[str, Any]]:
        """تصدير بصيغة مناسبة لنشر تيليجرام (صور + نص)."""
        exports = []
        
        # بطاقات الملخص كصور
        for card in visual.summary_cards:
            exports.append({
                "type": "image_card",
                "data": card,
                "caption": f"{visual.symbol} - {card.get('title', '')}",
            })
        
        # إنفوجرافيك المستويات
        for info in visual.infographics:
            if info["type"] in ("key_levels", "scenarios", "trade_setup"):
                exports.append({
                    "type": "infographic",
                    "data": info,
                    "caption": f"{visual.symbol} - {info.get('title_ar', info.get('title', ''))}",
                })
        
        return exports


def create_visual_generator(style: VisualStyle = VisualStyle.PROFESSIONAL) -> VisualAnalysisGenerator:
    return VisualAnalysisGenerator(style)


__all__ = [
    "ChartConfig",
    "ChartType",
    "VisualAnalysis",
    "VisualAnalysisGenerator",
    "VisualStyle",
    "create_visual_generator",
]