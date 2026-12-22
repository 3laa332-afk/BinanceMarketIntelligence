from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.ai.analysis_engine import AIAnalysisEngine
from app.engines.market_analyzer import ComprehensiveAnalysis
from app.engines.recommendation_engine import TradingRecommendation
from app.financial_terms import (
    ContentType,
    FinancialTerm,
    MarketType,
    PublicationStatus,
    format_percentage,
    format_price,
    format_volume,
    term,
)

log = logging.getLogger(__name__)


class ContentLength(StrEnum):
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"


@dataclass
class ContentDraft:
    draft_id: str
    content_type: ContentType
    symbol: str
    market_type: MarketType
    title: str
    content: str
    summary: str
    key_points: list[str]
    tags: list[str]
    word_count: int
    reading_time_minutes: int
    status: PublicationStatus
    generated_at: datetime
    source_analysis: dict[str, Any] = field(default_factory=dict)
    source_recommendation_id: str | None = None
    review_notes: str | None = None
    published_at: datetime | None = None
    platform_post_id: str | None = None


class FinancialContentWriter:
    """كاتب المحتوى المالي الاحترافي - ينتج 10+ أنواع محتوى للنشر."""
    
    # قوالب لكل نوع محتوى
    CONTENT_TEMPLATES = {
        ContentType.DAILY_TECHNICAL: {
            "structure": [
                "market_overview",
                "key_levels",
                "price_action",
                "volume_analysis",
                "indicators",
                "scenarios",
                "conclusion",
            ],
            "tone": "professional_analytical",
            "target_length": ContentLength.MEDIUM,
        },
        ContentType.WEEKLY_MARKET: {
            "structure": [
                "weekly_summary",
                "btc_dominance",
                "market_breadth",
                "sector_rotation",
                "key_events",
                "outlook",
            ],
            "tone": "comprehensive",
            "target_length": ContentLength.LONG,
        },
        ContentType.COIN_ANALYSIS: {
            "structure": [
                "introduction",
                "fundamentals",
                "technical_structure",
                "on_chain_metrics",
                "derivatives",
                "risk_factors",
                "conclusion",
            ],
            "tone": "deep_dive",
            "target_length": ContentLength.LONG,
        },
        ContentType.MARKET_INTELLIGENCE: {
            "structure": [
                "executive_summary",
                "flow_analysis",
                "liquidity_map",
                "derivatives_signals",
                "whale_activity",
                "correlations",
                "actionable_insights",
            ],
            "tone": "intelligence_brief",
            "target_length": ContentLength.MEDIUM,
        },
        ContentType.TRADE_OPPORTUNITY: {
            "structure": [
                "setup_description",
                "entry_rationale",
                "risk_management",
                "target_levels",
                "invalidation",
                "position_sizing",
            ],
            "tone": "actionable",
            "target_length": ContentLength.SHORT,
        },
        ContentType.RISK_WARNING: {
            "structure": [
                "alert_summary",
                "risk_factors",
                "affected_assets",
                "scenario_analysis",
                "protective_measures",
                "monitoring_points",
            ],
            "tone": "cautious",
            "target_length": ContentLength.SHORT,
        },
        ContentType.LIQUIDITY_REPORT: {
            "structure": [
                "liquidity_overview",
                "orderbook_analysis",
                "key_zones",
                "sweep_analysis",
                "market_maker_behavior",
                "implications",
            ],
            "tone": "technical",
            "target_length": ContentLength.MEDIUM,
        },
        ContentType.WHALE_MOVEMENT: {
            "structure": [
                "activity_summary",
                "large_transactions",
                "accumulation_distribution",
                "exchange_flows",
                "market_impact",
                "outlook",
            ],
            "tone": "investigative",
            "target_length": ContentLength.MEDIUM,
        },
        ContentType.DERIVATIVES_ANALYSIS: {
            "structure": [
                "open_interest_analysis",
                "funding_rates",
                "basis_term_structure",
                "liquidation_map",
                "options_flow",
                "strategy_implications",
            ],
            "tone": "derivatives_focused",
            "target_length": ContentLength.MEDIUM,
        },
        ContentType.EDUCATIONAL: {
            "structure": [
                "concept_introduction",
                "practical_application",
                "common_mistakes",
                "advanced_tips",
                "real_example",
                "summary",
            ],
            "tone": "educational",
            "target_length": ContentLength.LONG,
        },
    }
    
    # مصطلحات الانتقال للربط بين الفقرات
    TRANSITIONS = {
        "professional_analytical": [
            "بناءً على ما سبق،", "من ناحية أخرى،", "علاوة على ذلك،",
            "في المقابل،", "لذلك،", "نستنتج أن",
        ],
        "comprehensive": [
            "في السياق الأوسع،", "عند النظر إلى الصورة الكاملة،",
            "بالإضافة إلى ما ذكر،", "هذا يقودنا إلى",
        ],
        "deep_dive": [
            "على مستوى أعمق،", "تحليل البيانات يكشف أن",
            "من منظور آخر،", "البيانات تشير إلى",
        ],
        "intelligence_brief": [
            "تشير المؤشرات إلى", "الرصد يظهر", "النمط يتكرر",
            "هذا يتماشى مع", "نلاحظ أن",
        ],
        "actionable": [
            "الفرصة تكمن في", "نقطة الدخول المثالية", "إدارة المخاطر تتطلب",
            "الهدف التالي", "شرط الإلغاء",
        ],
        "cautious": [
            "تحذير هام:", "يجب الحذر من", "المخاطر تشمل",
            "ينصح بـ", "مراقبة",
        ],
        "technical": [
            "تحليل السيولة يكشف", "دفتر الأوامر يظهر", "المستويات الحرجة",
            "الاختلال يشير إلى", "التدفق يؤكد",
        ],
        "investigative": [
            "الرصد يكشف", "الحركة غير الاعتيادية", "التحليل يشير",
            "الأدلة تظهر", "النمط يتطابق مع",
        ],
        "derivatives_focused": [
            "العقود الآجلة تظهر", "معدل التمويل يشير", "الأساس يكشف",
            "التصفيات تؤكد", "التدفقات في الخيارات",
        ],
        "educational": [
            "المفهوم الأساسي", "في الممارسة", "الخطأ الشائع",
            "نصيحة متقدمة", "مثال واقعي", "الخلاصة",
        ],
    }

    def __init__(self, ai_engine: AIAnalysisEngine | None = None):
        self.ai_engine = ai_engine
        self.drafts: dict[str, ContentDraft] = {}
    
    def _get_tone_transitions(self, tone: str) -> list[str]:
        return self.TRANSITIONS.get(tone, self.TRANSITIONS["professional_analytical"])
    
    def _format_section_title(self, title: str, tone: str) -> str:
        """تنسيق عنوان القسم حسب النبرة."""
        if tone == "intelligence_brief":
            return f"📊 {title}"
        elif tone == "actionable":
            return f"🎯 {title}"
        elif tone == "cautious":
            return f"⚠️ {title}"
        elif tone == "technical":
            return f"📈 {title}"
        elif tone == "investigative":
            return f"🐋 {title}"
        elif tone == "derivatives_focused":
            return f"📊 {title}"
        elif tone == "educational":
            return f"🎓 {title}"
        elif tone == "deep_dive":
            return f"🔍 {title}"
        return f"## {title}"
    
    def _build_market_overview(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء نظرة عامة على السوق."""
        trend_ar = {
            "uptrend": "صاعد",
            "downtrend": "هابط",
            "neutral": "جانبي",
        }[analysis.market_structure.trend]
        
        return (
            f"يتداول {analysis.symbol} عند {format_price(analysis.raw_data.get('price', 0))} "
            f"في هيكل سوق {trend_ar} بقوة {analysis.market_structure.trend_strength:.0f}/100. "
            f"تغير 24 ساعة: {format_percentage(analysis.raw_data.get('price_change_pct', 0))}. "
            f"حجم التداول: {format_volume(analysis.raw_data.get('quote_volume', 0))}."
        )
    
    def _build_key_levels(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء مستويات الدعم والمقاومة."""
        supports = analysis.market_structure.key_levels.get("support", [])
        resistances = analysis.market_structure.key_levels.get("resistance", [])
        
        parts = []
        if supports:
            parts.append(f"الدعم: {', '.join(format_price(s) for s in supports[:3])}")
        if resistances:
            parts.append(f"المقاومة: {', '.join(format_price(r) for r in resistances[:3])}")
        
        # إضافة مستويات من السيولة
        for zone in analysis.liquidity_analysis.key_liquidity_zones:
            ztype = "دعم" if zone.get("type") == "support" else "مقاومة"
            parts.append(f"{ztype} سيولة: {format_price(zone.get('price', 0))} (قوة {zone.get('strength', 0):.1f}σ)")
        
        return " | ".join(parts) if parts else "المستويات قيد التكوين - راقب الاختراقات."
    
    def _build_price_action(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء تحليل حركة السعر."""
        pa = analysis.price_action
        phase_ar = {
            "accumulation": "التراكم",
            "distribution": "التوزيع",
            "markup": "الارتفاع التدريجي",
            "markdown": "الانخفاض التدريجي",
            "reaccumulation": "إعادة التراكم",
            "redistribution": "إعادة التوزيع",
            "transition": "مرحلة انتقالية",
        }[pa.current_phase]
        
        breakout_ar = {
            "confirmed": "اختراق مؤكد",
            "failed": "اختراق فاشل",
            "testing": "اختبار مستوى",
            "none": "لا يوجد اختراق",
        }[pa.breakout_status]
        
        return (
            f"المرحلة الحالية: {phase_ar}. {pa.candle_analysis}. "
            f"حالة الاختراق: {breakout_ar}."
        )
    
    def _build_volume_analysis(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء تحليل أحجام التداول."""
        va = analysis.volume_analysis
        vol_trend_ar = {
            "increasing": "متصاعد",
            "decreasing": "متناقص",
            "stable": "مستقر",
        }[va.volume_trend]
        
        parts = [
            f"اتجاه الحجم: {vol_trend_ar}.",
            va.delta_analysis,
            va.cvd_analysis,
        ]
        
        if va.anomaly_detected:
            parts.append("⚠️ تم رصد شذوذ في أحجام التداول (Z-score > 2).")
        
        return " ".join(parts)
    
    def _build_indicators(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء المؤشرات الفنية."""
        parts = []
        
        # الذكاء
        intel = analysis.raw_data.get("intelligence_score")
        if intel:
            parts.append(f"إشارة الذكاء: {intel}/100 ({analysis.raw_data.get('intelligence_regime', 'غير محدد')}).")
        
        # RSI
        if isinstance(analysis.ai_analysis, dict) and analysis.ai_analysis.get("chart"):
            chart = analysis.ai_analysis["chart"]
            rsi = chart.get("rsi14")
            if rsi:
                rsi_state = "ذروة شراء" if rsi > 70 else "ذروة بيع" if rsi < 30 else "محايد"
                parts.append(f"RSI 14: {rsi:.1f} ({rsi_state}).")
        
        # تمويل
        funding = analysis.raw_data.get("funding_rate", 0)
        if funding != 0:
            fund_dir = "موجب" if funding > 0 else "سالب"
            parts.append(f"معدل التمويل: {fund_dir} {format_percentage(funding * 100)}.")
        
        # فائدة مفتوحة
        oi_change = analysis.raw_data.get("open_interest_change_pct", 0)
        if oi_change != 0:
            oi_dir = "توسع" if oi_change > 0 else "انكماش"
            parts.append(f"الفائدة المفتوحة: {oi_dir} {format_percentage(oi_change)}.")
        
        return " ".join(parts) if parts else "المؤشرات في منطقة محايدة."
    
    def _build_scenarios(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء السيناريوهات."""
        scenarios = analysis.scenarios
        parts = []
        
        for name, scenario in [
            ("الصعودي", scenarios.bullish),
            ("الهبوطي", scenarios.bearish),
            ("الجانبي", scenarios.neutral),
        ]:
            prob = scenario.probability
            if prob > 0:
                parts.append(
                    f"{name} ({prob}%): {scenario.description} "
                    f"الأهداف: {', '.join(format_price(t) for t in scenario.targets[:2]) if scenario.targets else 'غير محدد'}."
                )
        
        most_likely_ar = {
            "bullish": "الصعودي",
            "bearish": "الهبوطي",
            "neutral": "الجانبي",
        }[scenarios.most_likely.value]
        
        parts.insert(0, f"السيناريو الأكثر احتمالاً: {most_likely_ar}.")
        
        return " ".join(parts)
    
    def _build_invalidation(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء شروط الإلغاء."""
        if not analysis.invalidation_conditions:
            return "لا توجد شروط إلغاء محددة."
        
        items = [f"{i+1}. {cond}" for i, cond in enumerate(analysis.invalidation_conditions[:4])]
        return "شروط إلغاء التوقع:\n" + "\n".join(items)
    
    def _build_conclusion(self, analysis: ComprehensiveAnalysis) -> str:
        """بناء الخاتمة."""
        confidence = analysis.confidence_score
        conf_text = (
            "عالية" if confidence >= 80 else
            "متوسطة" if confidence >= 60 else
            "منخفضة"
        )
        
        return (
            f"مستوى الثقة: {conf_text} ({confidence:.0f}%). "
            f"جودة البيانات: {analysis.data_quality}. "
            f"يُنصح بمتابعة المستويات المحورية وظروف الإلغاء المذكورة. "
            f"هذا تحليل تعليمي/معلوماتي وليس نصيحة مالية."
        )
    
    def _generate_from_analysis(
        self,
        analysis: ComprehensiveAnalysis,
        content_type: ContentType,
        length: ContentLength,
    ) -> tuple[str, str, list[str], list[str]]:
        """توليد المحتوى من التحليل (بدون AI)."""
        template = self.CONTENT_TEMPLATES[content_type]
        tone = template["tone"]
        transitions = self._get_tone_transitions(tone)
        
        # دوال بناء الأقسام
        section_builders = {
            "market_overview": self._build_market_overview,
            "key_levels": self._build_key_levels,
            "price_action": self._build_price_action,
            "volume_analysis": self._build_volume_analysis,
            "indicators": self._build_indicators,
            "scenarios": self._build_scenarios,
            "invalidation": self._build_invalidation,
            "conclusion": self._build_conclusion,
            # أقسام إضافية لأنواع المحتوى الأخرى
            "weekly_summary": lambda a: self._build_market_overview(a),
            "btc_dominance": lambda a: f"هيمنة BTC: {a.raw_data.get('BTC.D', 'غير متاح')}%. نظام السوق: {a.raw_data.get('dominance_regime', 'غير محدد')}.",
            "market_breadth": lambda a: "اتساع السوق: مراقبة عدد العملات الصاعدة مقابل الهابطة.",
            "sector_rotation": lambda a: "تدوير القطاعات: راقب تدفقات القطاعات الرئيسية.",
            "key_events": lambda a: "الأحداث الرئيسية: راقب الأجندة الاقتصادية وإصدارات التوكنز.",
            "outlook": lambda a: self._build_conclusion(a),
            "introduction": lambda a: f"تحليل معمق لـ {analysis.symbol} - {self._build_market_overview(a)}",
            "fundamentals": lambda a: f"الأساسيات: حجم تداول {format_volume(a.raw_data.get('quote_volume', 0))}. تغير 24س {format_percentage(a.raw_data.get('price_change_pct', 0))}.",
            "technical_structure": lambda a: self._build_price_action(a) + " " + self._build_key_levels(a),
            "on_chain_metrics": lambda a: "المقاييس على السلسلة: غير متاحة في التحليل الحالي.",
            "derivatives": lambda a: f"المشتقات: تمويل {format_percentage(a.raw_data.get('funding_rate', 0) * 100)}. فائدة مفتوحة {format_percentage(a.raw_data.get('open_interest_change_pct', 0))}.",
            "risk_factors": lambda a: self._build_invalidation(a),
            "executive_summary": lambda a: self._build_market_overview(a),
            "flow_analysis": lambda a: a.volume_analysis.delta_analysis + " " + a.volume_analysis.cvd_analysis,
            "liquidity_map": lambda a: a.liquidity_analysis.orderbook_imbalance_interpretation,
            "derivatives_signals": lambda a: a.derivatives_analysis.funding_interpretation + " " + a.derivatives_analysis.basis_analysis,
            "whale_activity": lambda a: f"نشاط المحافظ الكبيرة: {a.raw_data.get('large_trade_count', 0)} صفقة، قيمة {format_volume(a.raw_data.get('large_trade_notional', 0))}.",
            "correlations": lambda a: a.market_context.btc_correlation,
            "actionable_insights": lambda a: self._build_scenarios(a),
            "setup_description": lambda a: self._build_market_overview(a),
            "entry_rationale": lambda a: self._build_scenarios(a),
            "risk_management": lambda a: self._build_invalidation(a),
            "target_levels": lambda a: "الأهداف: " + ", ".join(format_price(t) for t in a.scenarios.bullish.targets[:3]) if a.scenarios.most_likely.value == "bullish" else ", ".join(format_price(t) for t in a.scenarios.bearish.targets[:3]),
            "position_sizing": lambda a: f"حجم المركز المقترح: 1-2% من رأس المال مع وقف خسارة عند {format_price(a.market_structure.key_levels.get('support', [0])[0]) if a.scenarios.most_likely.value == 'bullish' else format_price(a.market_structure.key_levels.get('resistance', [0])[0])}.",
            "alert_summary": lambda a: f"⚠️ تنبيه: {analysis.symbol} يظهر إشارات {analysis.market_structure.trend} مع مخاطر مرتفعة.",
            "affected_assets": lambda a: f"الأصول المتأثرة: {analysis.symbol} والعملات المرتبطة.",
            "scenario_analysis": lambda a: self._build_scenarios(a),
            "protective_measures": lambda a: "الإجراءات الوقائية: تقليل حجم المركز، تشديد وقف الخسارة، تجنب الرافعة العالية.",
            "monitoring_points": lambda a: self._build_invalidation(a),
            "liquidity_overview": lambda a: a.liquidity_analysis.orderbook_imbalance_interpretation,
            "orderbook_analysis": lambda a: f"تحليل دفتر الأوامر: اختلال {a.raw_data.get('imbalance', 0):+.4f}. سبريد {a.raw_data.get('spread_bps', 0):.1f} نقطة أساس.",
            "key_zones": lambda a: self._build_key_levels(a),
            "sweep_analysis": lambda a: " | ".join([f"{s['direction']} نحو {format_price(s['target_zone'])}" for s in a.liquidity_analysis.liquidity_sweeps[:2]]) if a.liquidity_analysis.liquidity_sweeps else "لا توجد عمليات سحب سيولة رصدت مؤخراً.",
            "market_maker_behavior": lambda a: "سلوك صانع السوق: مراقبة جدران السيولة وتغيرات الاختلال.",
            "implications": lambda a: self._build_scenarios(a),
            "activity_summary": lambda a: f"ملخص النشاط: {a.raw_data.get('large_trade_count', 0)} صفقة كبيرة بقيمة {format_volume(a.raw_data.get('large_trade_notional', 0))}.",
            "large_transactions": lambda a: "المعاملات الكبيرة: رصد نشاط محافظ غير اعتيادية.",
            "accumulation_distribution": lambda a: f"CVD: {format_volume(a.raw_data.get('cvd', 0))} - {'تراكم' if a.raw_data.get('cvd', 0) > 0 else 'توزيع'}.",
            "exchange_flows": lambda a: "تدفقات المنصات: مراقبة صافي التدفقات.",
            "market_impact": lambda a: f"التأثير على السوق: {'إيجابي' if a.raw_data.get('delta', 0) > 0 else 'سلبي'} بناءً على دلتا التدفق.",
            "outlook": lambda a: self._build_conclusion(a),
            "open_interest_analysis": lambda a: f"الفائدة المفتوحة: {format_volume(a.raw_data.get('open_interest', 0))} ({'توسع' if a.raw_data.get('open_interest_change_pct', 0) > 0 else 'انكماش'} {format_percentage(a.raw_data.get('open_interest_change_pct', 0))}).",
            "funding_rates": lambda a: f"معدلات التمويل: {format_percentage(a.raw_data.get('funding_rate', 0) * 100)} ({'مراكز شراء تدفع' if a.raw_data.get('funding_rate', 0) > 0 else 'مراكز بيع تدفع'}).",
            "basis_term_structure": lambda a: f"الأساس (Basis): {format_percentage(a.raw_data.get('basis_pct', 0))}.",
            "liquidation_map": lambda a: f"خريطة التصفيات: {format_volume(a.raw_data.get('liquidations_1m', 0))} في الدقيقة الأخيرة.",
            "options_flow": lambda a: "تدفقات الخيارات: غير متاحة في التحليل الحالي.",
            "strategy_implications": lambda a: self._build_scenarios(a),
            "concept_introduction": lambda a: f"مفهوم: تحليل {analysis.symbol} باستخدام {term(FinancialTerm.MARKET_STRUCTURE)} و {term(FinancialTerm.ORDER_FLOW)}.",
            "practical_application": lambda a: self._build_price_action(a),
            "common_mistakes": lambda a: "الأخطاء الشائعة: التداول دون وقف خسارة، تجاهل السيولة، الإفراط في الرافعة.",
            "advanced_tips": lambda a: "نصائح متقدمة: استخدم CVD لتأكيد الاتجاه، راقب التمويل للمراكز الطويلة، لا تدخل عند فراغ السيولة.",
            "real_example": lambda a: f"مثال واقعي: {analysis.symbol} عند {format_price(a.raw_data.get('price', 0))} يوضح {analysis.market_structure.trend} structure.",
            "summary": lambda a: self._build_conclusion(a),
        }
        
        # بناء المحتوى
        sections = template["structure"]
        content_parts = []
        key_points = []
        
        for i, section in enumerate(sections):
            builder = section_builders.get(section)
            if builder:
                text = builder(analysis)
                title = self._format_section_title(section.replace("_", " ").title(), tone)
                
                # إضافة انتقال
                if i > 0 and transitions:
                    transition = transitions[i % len(transitions)]
                    text = f"{transition} {text}"
                
                content_parts.append(f"{title}\n{text}")
                
                # استخلاص نقطة رئيسية
                if len(text) > 20:
                    key_points.append(text[:100] + "...")
        
        # بناء المحتوى الكامل
        full_content = "\n\n".join(content_parts)
        
        # الملخص
        summary = f"{analysis.symbol}: {analysis.market_structure.trend} structure with {analysis.scenarios.most_likely.value} bias ({getattr(analysis.scenarios, analysis.scenarios.most_likely.value).probability}%). Key levels: {self._build_key_levels(analysis)}"
        
        # الوسوم
        tags = [
            f"#{analysis.symbol.replace('USDT', '')}",
            f"#{content_type.label_ar.replace(' ', '')}",
            "#تحليل_فني",
            "#Binance",
        ]
        
        # حساب الكلمات ووقت القراءة
        word_count = len(full_content.split())
        reading_time = max(1, word_count // 200)
        
        return full_content, summary, key_points, tags
    
    async def generate_content(
        self,
        analysis: ComprehensiveAnalysis,
        content_type: ContentType,
        length: ContentLength = ContentLength.MEDIUM,
        recommendation: TradingRecommendation | None = None,
    ) -> ContentDraft:
        """توليد محتوى مالي احترافي."""
        log.info("Generating %s content for %s", content_type.value, analysis.symbol)
        
        draft_id = uuid.uuid4().hex[:12]
        
        # محاولة التوليد عبر AI أولاً
        ai_content = None
        if self.ai_engine and self.ai_engine.config.enabled:
            try:
                ai_result = await self.ai_engine.generate_content(
                    content_type,
                    analysis.symbol,
                    analysis.raw_data,
                    analysis.ai_analysis or {},
                    length=length.value,
                )
                if ai_result and ai_result.get("content"):
                    ai_content = ai_result
            except (ConnectionError, TimeoutError, OSError) as e:
                log.warning("AI content generation failed: %s", e)
        
        if ai_content:
            title = ai_content.get("title", f"{content_type.label_ar}: {analysis.symbol}")
            content = ai_content.get("content", "")
            summary = ai_content.get("summary", "")
            key_points = ai_content.get("key_points", [])
            tags = ai_content.get("tags", [])
            word_count = ai_content.get("word_count", len(content.split()))
            reading_time = ai_content.get("reading_time_minutes", max(1, word_count // 200))
        else:
            # التوليد المحلي
            title = f"{content_type.label_ar}: {analysis.symbol}"
            content, summary, key_points, tags = self._generate_from_analysis(
                analysis, content_type, length
            )
            word_count = len(content.split())
            reading_time = max(1, word_count // 200)
        
        draft = ContentDraft(
            draft_id=draft_id,
            content_type=content_type,
            symbol=analysis.symbol,
            market_type=analysis.market_type,
            title=title,
            content=content,
            summary=summary,
            key_points=key_points,
            tags=tags,
            word_count=word_count,
            reading_time_minutes=reading_time,
            status=PublicationStatus.DRAFT,
            generated_at=datetime.now(UTC),
            source_analysis={
                "trend": analysis.market_structure.trend,
                "confidence": analysis.confidence_score,
                "data_quality": analysis.data_quality,
            },
            source_recommendation_id=recommendation.recommendation_id if recommendation else None,
        )
        
        self.drafts[draft_id] = draft
        log.info("Generated draft %s (%s words, %d min read)", draft_id, word_count, reading_time)
        
        return draft
    
    async def generate_multiple(
        self,
        analysis: ComprehensiveAnalysis,
        content_types: list[ContentType],
        length: ContentLength = ContentLength.MEDIUM,
        recommendation: TradingRecommendation | None = None,
    ) -> dict[ContentType, ContentDraft]:
        """توليد عدة أنواع محتوى دفعة واحدة."""
        results = {}
        for ct in content_types:
            try:
                results[ct] = await self.generate_content(analysis, ct, length, recommendation)
            except (ConnectionError, TimeoutError, OSError) as e:
                log.error("Failed to generate %s: %s", ct.value, e)
        return results
    
    def get_draft(self, draft_id: str) -> ContentDraft | None:
        return self.drafts.get(draft_id)
    
    def update_draft_status(
        self,
        draft_id: str,
        status: PublicationStatus,
        review_notes: str | None = None,
        platform_post_id: str | None = None,
    ) -> ContentDraft | None:
        draft = self.drafts.get(draft_id)
        if draft:
            draft.status = status
            if review_notes:
                draft.review_notes = review_notes
            if platform_post_id:
                draft.platform_post_id = platform_post_id
            if status == PublicationStatus.PUBLISHED:
                draft.published_at = datetime.now(UTC)
        return draft
    
    def get_drafts_by_status(self, status: PublicationStatus) -> list[ContentDraft]:
        return [d for d in self.drafts.values() if d.status == status]
    
    def get_drafts_by_symbol(self, symbol: str) -> list[ContentDraft]:
        return [d for d in self.drafts.values() if d.symbol.upper() == symbol.upper()]


def create_content_writer(ai_engine: AIAnalysisEngine | None = None) -> FinancialContentWriter:
    return FinancialContentWriter(ai_engine)


__all__ = [
    "ContentDraft",
    "ContentLength",
    "FinancialContentWriter",
    "create_content_writer",
]