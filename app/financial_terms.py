from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class FinancialTerm(StrEnum):
    MARKET_STRUCTURE = "market_structure"
    MARKET_TREND = "market_trend"
    BULLISH = "bullish"
    BEARISH = "bearish"
    DOWNTREND = "downtrend"
    UPTREND = "uptrend"
    SUPPORT = "support"
    RESISTANCE = "resistance"
    BREAKOUT = "breakout"
    BREAKDOWN = "breakdown"
    LIQUIDITY = "liquidity"
    LIQUIDITY_SWEEP = "liquidity_sweep"
    STOP_HUNT = "stop_hunt"
    ORDER_FLOW = "order_flow"
    VOLUME_PROFILE = "volume_profile"
    OPEN_INTEREST = "open_interest"
    FUNDING_RATE = "funding_rate"
    LONG_POSITION = "long_position"
    SHORT_POSITION = "short_position"
    RISK_REWARD_RATIO = "risk_reward_ratio"
    ENTRY_ZONE = "entry_zone"
    TAKE_PROFIT = "take_profit"
    STOP_LOSS = "stop_loss"
    CONFIRMATION = "confirmation"
    VOLATILITY = "volatility"
    MARKET_SENTIMENT = "market_sentiment"
    KEY_LEVELS = "key_levels"
    FAKEOUT = "fakeout"
    TRAP = "trap"
    ACCUMULATION = "accumulation"
    DISTRIBUTION = "distribution"
    MARKET_MAKER = "market_maker"
    WHALE = "whale"
    RETAIL = "retail"
    LIQUIDATION = "liquidation"
    MARGIN_CALL = "margin_call"
    FUNDING_POSITIVE = "funding_positive"
    FUNDING_NEGATIVE = "funding_negative"
    BASIS = "basis"
    CONTANGO = "contango"
    BACKWARDATION = "backwardation"
    DELTA = "delta"
    CVD = "cvd"
    ORDER_BOOK_IMBALANCE = "order_book_imbalance"
    DEPTH_IMBALANCE = "depth_imbalance"
    BID_ASK_SPREAD = "bid_ask_spread"
    SLIPPAGE = "slippage"
    MARKET_ORDER = "market_order"
    LIMIT_ORDER = "limit_order"
    STOP_MARKET = "stop_market"
    STOP_LIMIT = "stop_limit"
    TIMEFRAME_5M = "5m"
    TIMEFRAME_15M = "15m"
    TIMEFRAME_1H = "1h"
    TIMEFRAME_4H = "4h"
    TIMEFRAME_1D = "1d"
    SPOT = "spot"
    FUTURES = "futures"
    PERPETUAL = "perpetual"
    QUARTERLY = "quarterly"
    SCENARIO_BULLISH = "scenario_bullish"
    SCENARIO_BEARISH = "scenario_bearish"
    SCENARIO_NEUTRAL = "scenario_neutral"
    INVALIDATION = "invalidation"
    CONFIDENCE = "confidence"
    PROBABILITY = "probability"
    RISK = "risk"
    REWARD = "reward"
    POSITION_SIZE = "position_size"
    LEVERAGE = "leverage"
    MARGIN = "margin"
    COLLATERAL = "collateral"
    UNREALIZED_PNL = "unrealized_pnl"
    REALIZED_PNL = "realized_pnl"
    DRAWDOWN = "drawdown"
    MAX_DRAWDOWN = "max_drawdown"
    SHARPE_RATIO = "sharpe_ratio"
    WIN_RATE = "win_rate"
    PROFIT_FACTOR = "profit_factor"
    EXPECTED_VALUE = "expected_value"


ARABIC_TERMS: Final[dict[FinancialTerm, str]] = {
    FinancialTerm.MARKET_STRUCTURE: "هيكل السوق",
    FinancialTerm.MARKET_TREND: "اتجاه السوق",
    FinancialTerm.BULLISH: "صعودي",
    FinancialTerm.BEARISH: "هبوطي",
    FinancialTerm.DOWNTREND: "اتجاه هابط",
    FinancialTerm.UPTREND: "اتجاه صاعد",
    FinancialTerm.SUPPORT: "منطقة الدعم",
    FinancialTerm.RESISTANCE: "منطقة المقاومة",
    FinancialTerm.BREAKOUT: "اختراق سعري",
    FinancialTerm.BREAKDOWN: "كسر هبوطي",
    FinancialTerm.LIQUIDITY: "السيولة",
    FinancialTerm.LIQUIDITY_SWEEP: "سحب السيولة",
    FinancialTerm.STOP_HUNT: "اصطياد أوامر وقف الخسارة",
    FinancialTerm.ORDER_FLOW: "تدفق الأوامر",
    FinancialTerm.VOLUME_PROFILE: "توزيع أحجام التداول",
    FinancialTerm.OPEN_INTEREST: "الفائدة المفتوحة",
    FinancialTerm.FUNDING_RATE: "معدل التمويل",
    FinancialTerm.LONG_POSITION: "مركز شراء",
    FinancialTerm.SHORT_POSITION: "مركز بيع",
    FinancialTerm.RISK_REWARD_RATIO: "نسبة العائد إلى المخاطرة",
    FinancialTerm.ENTRY_ZONE: "منطقة الدخول",
    FinancialTerm.TAKE_PROFIT: "جني الأرباح",
    FinancialTerm.STOP_LOSS: "وقف الخسارة",
    FinancialTerm.CONFIRMATION: "تأكيد الإشارة",
    FinancialTerm.VOLATILITY: "التقلب السعري",
    FinancialTerm.MARKET_SENTIMENT: "معنويات السوق",
    FinancialTerm.KEY_LEVELS: "المستويات السعرية المحورية",
    FinancialTerm.FAKEOUT: "اختراق كاذب",
    FinancialTerm.TRAP: "فخ سعري",
    FinancialTerm.ACCUMULATION: "تراكم",
    FinancialTerm.DISTRIBUTION: "توزيع",
    FinancialTerm.MARKET_MAKER: "صانع السوق",
    FinancialTerm.WHALE: "حوت",
    FinancialTerm.RETAIL: "مستثمرون أفراد",
    FinancialTerm.LIQUIDATION: "تصفية",
    FinancialTerm.MARGIN_CALL: "نداء الهامش",
    FinancialTerm.FUNDING_POSITIVE: "تمويل موجب",
    FinancialTerm.FUNDING_NEGATIVE: "تمويل سالب",
    FinancialTerm.BASIS: "الفارق بين الفوري والعقود",
    FinancialTerm.CONTANGO: "كونتانجو",
    FinancialTerm.BACKWARDATION: "باكوورديشن",
    FinancialTerm.DELTA: "دلتا",
    FinancialTerm.CVD: "التدفق التراكمي (CVD)",
    FinancialTerm.ORDER_BOOK_IMBALANCE: "اختلال دفتر الأوامر",
    FinancialTerm.DEPTH_IMBALANCE: "اختلال عمق السوق",
    FinancialTerm.BID_ASK_SPREAD: "فارق العرض والطلب",
    FinancialTerm.SLIPPAGE: "الانزلاق السعري",
    FinancialTerm.MARKET_ORDER: "أمر سوق",
    FinancialTerm.LIMIT_ORDER: "أمر محدد",
    FinancialTerm.STOP_MARKET: "وقف سوق",
    FinancialTerm.STOP_LIMIT: "وقف محدد",
    FinancialTerm.TIMEFRAME_5M: "5 دقائق",
    FinancialTerm.TIMEFRAME_15M: "15 دقيقة",
    FinancialTerm.TIMEFRAME_1H: "ساعة",
    FinancialTerm.TIMEFRAME_4H: "4 ساعات",
    FinancialTerm.TIMEFRAME_1D: "يوم",
    FinancialTerm.SPOT: "فوري",
    FinancialTerm.FUTURES: "عقود آجلة",
    FinancialTerm.PERPETUAL: "عقود دائمة",
    FinancialTerm.QUARTERLY: "عقود ربع سنوية",
    FinancialTerm.SCENARIO_BULLISH: "سيناريو صعودي",
    FinancialTerm.SCENARIO_BEARISH: "سيناريو هبوطي",
    FinancialTerm.SCENARIO_NEUTRAL: "سيناريو جانبي",
    FinancialTerm.INVALIDATION: "إلغاء التوقع",
    FinancialTerm.CONFIDENCE: "مستوى الثقة",
    FinancialTerm.PROBABILITY: "الاحتمال",
    FinancialTerm.RISK: "المخاطرة",
    FinancialTerm.REWARD: "العائد",
    FinancialTerm.POSITION_SIZE: "حجم المركز",
    FinancialTerm.LEVERAGE: "الرافعة المالية",
    FinancialTerm.MARGIN: "الهامش",
    FinancialTerm.COLLATERAL: "الضمان",
    FinancialTerm.UNREALIZED_PNL: "ربح/خسارة غير محقق",
    FinancialTerm.REALIZED_PNL: "ربح/خسارة محقق",
    FinancialTerm.DRAWDOWN: "التراجع",
    FinancialTerm.MAX_DRAWDOWN: "التراجع الأقصى",
    FinancialTerm.SHARPE_RATIO: "نسبة شارب",
    FinancialTerm.WIN_RATE: "نسبة الفوز",
    FinancialTerm.PROFIT_FACTOR: "عامل الربح",
    FinancialTerm.EXPECTED_VALUE: "القيمة المتوقعة",
}


ENGLISH_TERMS: Final[dict[FinancialTerm, str]] = {
    FinancialTerm.MARKET_STRUCTURE: "Market Structure",
    FinancialTerm.MARKET_TREND: "Market Trend",
    FinancialTerm.BULLISH: "Bullish",
    FinancialTerm.BEARISH: "Bearish",
    FinancialTerm.DOWNTREND: "Downtrend",
    FinancialTerm.UPTREND: "Uptrend",
    FinancialTerm.SUPPORT: "Support",
    FinancialTerm.RESISTANCE: "Resistance",
    FinancialTerm.BREAKOUT: "Breakout",
    FinancialTerm.BREAKDOWN: "Breakdown",
    FinancialTerm.LIQUIDITY: "Liquidity",
    FinancialTerm.LIQUIDITY_SWEEP: "Liquidity Sweep",
    FinancialTerm.STOP_HUNT: "Stop Hunt",
    FinancialTerm.ORDER_FLOW: "Order Flow",
    FinancialTerm.VOLUME_PROFILE: "Volume Profile",
    FinancialTerm.OPEN_INTEREST: "Open Interest",
    FinancialTerm.FUNDING_RATE: "Funding Rate",
    FinancialTerm.LONG_POSITION: "Long Position",
    FinancialTerm.SHORT_POSITION: "Short Position",
    FinancialTerm.RISK_REWARD_RATIO: "Risk/Reward Ratio",
    FinancialTerm.ENTRY_ZONE: "Entry Zone",
    FinancialTerm.TAKE_PROFIT: "Take Profit",
    FinancialTerm.STOP_LOSS: "Stop Loss",
    FinancialTerm.CONFIRMATION: "Confirmation",
    FinancialTerm.VOLATILITY: "Volatility",
    FinancialTerm.MARKET_SENTIMENT: "Market Sentiment",
    FinancialTerm.KEY_LEVELS: "Key Levels",
    FinancialTerm.FAKEOUT: "Fakeout",
    FinancialTerm.TRAP: "Trap",
    FinancialTerm.ACCUMULATION: "Accumulation",
    FinancialTerm.DISTRIBUTION: "Distribution",
    FinancialTerm.MARKET_MAKER: "Market Maker",
    FinancialTerm.WHALE: "Whale",
    FinancialTerm.RETAIL: "Retail",
    FinancialTerm.LIQUIDATION: "Liquidation",
    FinancialTerm.MARGIN_CALL: "Margin Call",
    FinancialTerm.FUNDING_POSITIVE: "Positive Funding",
    FinancialTerm.FUNDING_NEGATIVE: "Negative Funding",
    FinancialTerm.BASIS: "Basis",
    FinancialTerm.CONTANGO: "Contango",
    FinancialTerm.BACKWARDATION: "Backwardation",
    FinancialTerm.DELTA: "Delta",
    FinancialTerm.CVD: "CVD",
    FinancialTerm.ORDER_BOOK_IMBALANCE: "Order Book Imbalance",
    FinancialTerm.DEPTH_IMBALANCE: "Depth Imbalance",
    FinancialTerm.BID_ASK_SPREAD: "Bid-Ask Spread",
    FinancialTerm.SLIPPAGE: "Slippage",
    FinancialTerm.MARKET_ORDER: "Market Order",
    FinancialTerm.LIMIT_ORDER: "Limit Order",
    FinancialTerm.STOP_MARKET: "Stop Market",
    FinancialTerm.STOP_LIMIT: "Stop Limit",
    FinancialTerm.TIMEFRAME_5M: "5m",
    FinancialTerm.TIMEFRAME_15M: "15m",
    FinancialTerm.TIMEFRAME_1H: "1h",
    FinancialTerm.TIMEFRAME_4H: "4h",
    FinancialTerm.TIMEFRAME_1D: "1d",
    FinancialTerm.SPOT: "Spot",
    FinancialTerm.FUTURES: "Futures",
    FinancialTerm.PERPETUAL: "Perpetual",
    FinancialTerm.QUARTERLY: "Quarterly",
    FinancialTerm.SCENARIO_BULLISH: "Bullish Scenario",
    FinancialTerm.SCENARIO_BEARISH: "Bearish Scenario",
    FinancialTerm.SCENARIO_NEUTRAL: "Neutral Scenario",
    FinancialTerm.INVALIDATION: "Invalidation",
    FinancialTerm.CONFIDENCE: "Confidence",
    FinancialTerm.PROBABILITY: "Probability",
    FinancialTerm.RISK: "Risk",
    FinancialTerm.REWARD: "Reward",
    FinancialTerm.POSITION_SIZE: "Position Size",
    FinancialTerm.LEVERAGE: "Leverage",
    FinancialTerm.MARGIN: "Margin",
    FinancialTerm.COLLATERAL: "Collateral",
    FinancialTerm.UNREALIZED_PNL: "Unrealized PnL",
    FinancialTerm.REALIZED_PNL: "Realized PnL",
    FinancialTerm.DRAWDOWN: "Drawdown",
    FinancialTerm.MAX_DRAWDOWN: "Max Drawdown",
    FinancialTerm.SHARPE_RATIO: "Sharpe Ratio",
    FinancialTerm.WIN_RATE: "Win Rate",
    FinancialTerm.PROFIT_FACTOR: "Profit Factor",
    FinancialTerm.EXPECTED_VALUE: "Expected Value",
}


@dataclass(frozen=True)
class TermDefinition:
    key: FinancialTerm
    arabic: str
    english: str
    definition_ar: str
    definition_en: str


TERM_DEFINITIONS: Final[dict[FinancialTerm, TermDefinition]] = {
    FinancialTerm.MARKET_STRUCTURE: TermDefinition(
        key=FinancialTerm.MARKET_STRUCTURE,
        arabic=ARABIC_TERMS[FinancialTerm.MARKET_STRUCTURE],
        english=ENGLISH_TERMS[FinancialTerm.MARKET_STRUCTURE],
        definition_ar="ترتيب القمم والقيعان الذي يحدد اتجاه السوق وهيكله",
        definition_en="The arrangement of highs and lows that defines market direction and structure",
    ),
    FinancialTerm.MARKET_TREND: TermDefinition(
        key=FinancialTerm.MARKET_TREND,
        arabic=ARABIC_TERMS[FinancialTerm.MARKET_TREND],
        english=ENGLISH_TERMS[FinancialTerm.MARKET_TREND],
        definition_ar="الاتجاه العام لحركة السعر خلال فترة زمنية محددة",
        definition_en="The general direction of price movement over a specific time period",
    ),
    FinancialTerm.SUPPORT: TermDefinition(
        key=FinancialTerm.SUPPORT,
        arabic=ARABIC_TERMS[FinancialTerm.SUPPORT],
        english=ENGLISH_TERMS[FinancialTerm.SUPPORT],
        definition_ar="مستوى سعري يتوقع أن يجد فيه السعر طلباً كافياً لوقف الهبوط",
        definition_en="A price level where buying interest is expected to be strong enough to prevent further decline",
    ),
    FinancialTerm.RESISTANCE: TermDefinition(
        key=FinancialTerm.RESISTANCE,
        arabic=ARABIC_TERMS[FinancialTerm.RESISTANCE],
        english=ENGLISH_TERMS[FinancialTerm.RESISTANCE],
        definition_ar="مستوى سعري يتوقع أن يجد فيه السعر عرضاً كافياً لوقف الصعود",
        definition_en="A price level where selling pressure is expected to be strong enough to prevent further rise",
    ),
    FinancialTerm.BREAKOUT: TermDefinition(
        key=FinancialTerm.BREAKOUT,
        arabic=ARABIC_TERMS[FinancialTerm.BREAKOUT],
        english=ENGLISH_TERMS[FinancialTerm.BREAKOUT],
        definition_ar="اختراق السعر لمستوى مقاومة أو دعم مهم مع حجم تداول متزايد",
        definition_en="Price breaking through a significant resistance or support level with increased volume",
    ),
    FinancialTerm.LIQUIDITY: TermDefinition(
        key=FinancialTerm.LIQUIDITY,
        arabic=ARABIC_TERMS[FinancialTerm.LIQUIDITY],
        english=ENGLISH_TERMS[FinancialTerm.LIQUIDITY],
        definition_ar="سهولة تنفيذ الأوامر دون تأثير كبير على السعر؛ تجمع أوامر في دفتر الطلبات",
        definition_en="Ease of executing orders without significant price impact; concentration of orders in the order book",
    ),
    FinancialTerm.ORDER_FLOW: TermDefinition(
        key=FinancialTerm.ORDER_FLOW,
        arabic=ARABIC_TERMS[FinancialTerm.ORDER_FLOW],
        english=ENGLISH_TERMS[FinancialTerm.ORDER_FLOW],
        definition_ar="تحليل أوامر الشراء والبيع المنفذة لفهم نوايا المشاركين في السوق",
        definition_en="Analysis of executed buy and sell orders to understand market participant intentions",
    ),
    FinancialTerm.OPEN_INTEREST: TermDefinition(
        key=FinancialTerm.OPEN_INTEREST,
        arabic=ARABIC_TERMS[FinancialTerm.OPEN_INTEREST],
        english=ENGLISH_TERMS[FinancialTerm.OPEN_INTEREST],
        definition_ar="إجمالي عدد العقود المفتوحة غير المنتهية في سوق المشتقات",
        definition_en="Total number of outstanding derivative contracts that have not been settled",
    ),
    FinancialTerm.FUNDING_RATE: TermDefinition(
        key=FinancialTerm.FUNDING_RATE,
        arabic=ARABIC_TERMS[FinancialTerm.FUNDING_RATE],
        english=ENGLISH_TERMS[FinancialTerm.FUNDING_RATE],
        definition_ar="الدفعة الدورية بين مراكز الشراء والبيع في العقود الدائمة لموازنة السعر مع الفوري",
        definition_en="Periodic payment between long and short positions in perpetual contracts to align price with spot",
    ),
    FinancialTerm.RISK_REWARD_RATIO: TermDefinition(
        key=FinancialTerm.RISK_REWARD_RATIO,
        arabic=ARABIC_TERMS[FinancialTerm.RISK_REWARD_RATIO],
        english=ENGLISH_TERMS[FinancialTerm.RISK_REWARD_RATIO],
        definition_ar="نسبة العائد المحتمل إلى المخاطرة المحتملة في صفقة تداول",
        definition_en="Ratio of potential profit to potential loss in a trade",
    ),
    FinancialTerm.STOP_LOSS: TermDefinition(
        key=FinancialTerm.STOP_LOSS,
        arabic=ARABIC_TERMS[FinancialTerm.STOP_LOSS],
        english=ENGLISH_TERMS[FinancialTerm.STOP_LOSS],
        definition_ar="أمر تلقائي لإغلاق المركز عند وصول السعر لمستوى محدد للحد من الخسارة",
        definition_en="Automatic order to close position when price reaches a specified level to limit loss",
    ),
    FinancialTerm.TAKE_PROFIT: TermDefinition(
        key=FinancialTerm.TAKE_PROFIT,
        arabic=ARABIC_TERMS[FinancialTerm.TAKE_PROFIT],
        english=ENGLISH_TERMS[FinancialTerm.TAKE_PROFIT],
        definition_ar="أمر تلقائي لإغلاق المركز عند وصول السعر لمستوى ربح مستهدف",
        definition_en="Automatic order to close position when price reaches a target profit level",
    ),
    FinancialTerm.CONFIRMATION: TermDefinition(
        key=FinancialTerm.CONFIRMATION,
        arabic=ARABIC_TERMS[FinancialTerm.CONFIRMATION],
        english=ENGLISH_TERMS[FinancialTerm.CONFIRMATION],
        definition_ar="إشارة تؤكد صحة التحليل أو التوقع قبل اتخاذ قرار التداول",
        definition_en="Signal confirming the validity of analysis or prediction before taking a trade decision",
    ),
    FinancialTerm.VOLATILITY: TermDefinition(
        key=FinancialTerm.VOLATILITY,
        arabic=ARABIC_TERMS[FinancialTerm.VOLATILITY],
        english=ENGLISH_TERMS[FinancialTerm.VOLATILITY],
        definition_ar="مقياس لتقلب السعر وحجم حركته خلال فترة زمنية",
        definition_en="Measure of price fluctuation magnitude over a time period",
    ),
    FinancialTerm.MARKET_SENTIMENT: TermDefinition(
        key=FinancialTerm.MARKET_SENTIMENT,
        arabic=ARABIC_TERMS[FinancialTerm.MARKET_SENTIMENT],
        english=ENGLISH_TERMS[FinancialTerm.MARKET_SENTIMENT],
        definition_ar="المزاج العام للمشاركين في السوق تجاه أصل أو سوق معين",
        definition_en="Overall attitude of market participants toward a particular asset or market",
    ),
    FinancialTerm.KEY_LEVELS: TermDefinition(
        key=FinancialTerm.KEY_LEVELS,
        arabic=ARABIC_TERMS[FinancialTerm.KEY_LEVELS],
        english=ENGLISH_TERMS[FinancialTerm.KEY_LEVELS],
        definition_ar="مستويات سعرية محورية يتفاعل عندها السعر بشكل متكرر",
        definition_en="Pivotal price levels where price reacts repeatedly",
    ),
    FinancialTerm.FAKEOUT: TermDefinition(
        key=FinancialTerm.FAKEOUT,
        arabic=ARABIC_TERMS[FinancialTerm.FAKEOUT],
        english=ENGLISH_TERMS[FinancialTerm.FAKEOUT],
        definition_ar="اختراق مستوى مهم لا يصمد ويعود السعر للنطاق السابق",
        definition_en="Break of a key level that fails to hold and price returns to previous range",
    ),
    FinancialTerm.DELTA: TermDefinition(
        key=FinancialTerm.DELTA,
        arabic=ARABIC_TERMS[FinancialTerm.DELTA],
        english=ENGLISH_TERMS[FinancialTerm.DELTA],
        definition_ar="صافي الفرق بين أوامر الشراء والبيع العدوانية المنفذة",
        definition_en="Net difference between aggressive buy and sell orders executed",
    ),
    FinancialTerm.CVD: TermDefinition(
        key=FinancialTerm.CVD,
        arabic=ARABIC_TERMS[FinancialTerm.CVD],
        english=ENGLISH_TERMS[FinancialTerm.CVD],
        definition_ar="التدفق التراكمي للصفقات (Cumulative Volume Delta) منذ بداية الجلسة",
        definition_en="Cumulative Volume Delta of trades since session start",
    ),
}


def term(key: FinancialTerm) -> str:
    """إرجاع المصطلح العربي للمفتاح."""
    return ARABIC_TERMS.get(key, key.value)


def term_en(key: FinancialTerm) -> str:
    """إرجاع المصطلح الإنجليزي للمفتاح."""
    return ENGLISH_TERMS.get(key, key.value)


def term_bilingual(key: FinancialTerm) -> str:
    """إرجاع المصطلح بالعربية مع الإنجليزي بين قوسين."""
    ar = ARABIC_TERMS.get(key, key.value)
    en = ENGLISH_TERMS.get(key, key.value)
    return f"{ar} ({en})"


def definition(key: FinancialTerm, language: str = "ar") -> str:
    """إرجاع تعريف المصطلح."""
    td = TERM_DEFINITIONS.get(key)
    if not td:
        return ""
    return td.definition_ar if language == "ar" else td.definition_en


def format_price(value: float, symbol: str = "USDT") -> str:
    """تنسيق السعر بالعربية مع العملة."""
    if value >= 1000:
        return f"{value:,.0f} {symbol}"
    elif value >= 1:
        return f"{value:,.2f} {symbol}"
    elif value >= 0.01:
        return f"{value:,.4f} {symbol}"
    else:
        return f"{value:,.6f} {symbol}"


def format_percentage(value: float) -> str:
    """تنسيق النسبة المئوية بالعربية."""
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def format_ratio(value: float) -> str:
    """تنسيق النسبة (Risk/Reward)."""
    return f"1:{value:.2f}" if value > 0 else "غير محدد"


def format_volume(value: float) -> str:
    """تنسيق أحجام التداول بالعربية."""
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f} مليار USDT"
    elif value >= 1_000_000:
        return f"{value / 1_000_000:.2f} مليون USDT"
    elif value >= 1_000:
        return f"{value / 1_000:.1f} ألف USDT"
    else:
        return f"{value:,.0f} USDT"


class Timeframe(StrEnum):
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"

    @property
    def label_ar(self) -> str:
        return {
            Timeframe.M5: "5 دقائق",
            Timeframe.M15: "15 دقيقة",
            Timeframe.H1: "ساعة",
            Timeframe.H4: "4 ساعات",
            Timeframe.D1: "يوم",
        }[self]

    @property
    def label_en(self) -> str:
        return self.value


class MarketType(StrEnum):
    SPOT = "spot"
    FUTURES = "futures"

    @property
    def label_ar(self) -> str:
        return {"spot": "فوري", "futures": "عقود آجلة"}[self]

    @property
    def label_en(self) -> str:
        return {"spot": "Spot", "futures": "Futures"}[self]


class Direction(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"

    @property
    def label_ar(self) -> str:
        return {
            Direction.BULLISH: "صعودي",
            Direction.BEARISH: "هبوطي",
            Direction.NEUTRAL: "جانبي",
        }[self]

    @property
    def label_en(self) -> str:
        return {
            Direction.BULLISH: "Bullish",
            Direction.BEARISH: "Bearish",
            Direction.NEUTRAL: "Neutral",
        }[self]


class ScenarioType(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"

    @property
    def label_ar(self) -> str:
        return {
            ScenarioType.BULLISH: "سيناريو صعودي",
            ScenarioType.BEARISH: "سيناريو هبوطي",
            ScenarioType.NEUTRAL: "سيناريو جانبي",
        }[self]


class ContentType(StrEnum):
    DAILY_TECHNICAL = "daily_technical"
    WEEKLY_MARKET = "weekly_market"
    COIN_ANALYSIS = "coin_analysis"
    MARKET_INTELLIGENCE = "market_intelligence"
    TRADE_OPPORTUNITY = "trade_opportunity"
    RISK_WARNING = "risk_warning"
    LIQUIDITY_REPORT = "liquidity_report"
    WHALE_MOVEMENT = "whale_movement"
    DERIVATIVES_ANALYSIS = "derivatives_analysis"
    EDUCATIONAL = "educational"

    @property
    def label_ar(self) -> str:
        return {
            ContentType.DAILY_TECHNICAL: "تحليل فني يومي",
            ContentType.WEEKLY_MARKET: "تحليل أسبوعي للسوق",
            ContentType.COIN_ANALYSIS: "تحليل عملة محددة",
            ContentType.MARKET_INTELLIGENCE: "تقرير استخبارات السوق",
            ContentType.TRADE_OPPORTUNITY: "اكتشاف فرصة تداول",
            ContentType.RISK_WARNING: "تحذير من مخاطر السوق",
            ContentType.LIQUIDITY_REPORT: "تقرير تدفق السيولة",
            ContentType.WHALE_MOVEMENT: "تحليل تحركات الحيتان",
            ContentType.DERIVATIVES_ANALYSIS: "تحليل المشتقات والعقود الآجلة",
            ContentType.EDUCATIONAL: "مقال تعليمي مالي احترافي",
        }[self]


class PublicationStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    REJECTED = "rejected"
    EXPIRED = "expired"

    @property
    def label_ar(self) -> str:
        return {
            PublicationStatus.DRAFT: "مسودة",
            PublicationStatus.PENDING_REVIEW: "بانتظار المراجعة",
            PublicationStatus.APPROVED: "موافق عليه",
            PublicationStatus.SCHEDULED: "مجدول للنشر",
            PublicationStatus.PUBLISHED: "منشور",
            PublicationStatus.REJECTED: "مرفوض",
            PublicationStatus.EXPIRED: "منتهي الصلاحية",
        }[self]


class RecommendationStatus(StrEnum):
    WATCH = "watch"
    ACTIVE = "active"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    HIT_TP = "hit_tp"
    HIT_SL = "hit_sl"
    PARTIAL = "partial"

    @property
    def label_ar(self) -> str:
        return {
            RecommendationStatus.WATCH: "مراقبة",
            RecommendationStatus.ACTIVE: "نشطة",
            RecommendationStatus.CANCELLED: "ملغاة",
            RecommendationStatus.EXPIRED: "منتهية",
            RecommendationStatus.HIT_TP: "أصابت الهدف",
            RecommendationStatus.HIT_SL: "أصابت الوقف",
            RecommendationStatus.PARTIAL: "جزئية",
        }[self]


__all__ = [
    "ARABIC_TERMS",
    "ENGLISH_TERMS",
    "TERM_DEFINITIONS",
    "ContentType",
    "Direction",
    "FinancialTerm",
    "MarketType",
    "PublicationStatus",
    "RecommendationStatus",
    "ScenarioType",
    "TermDefinition",
    "Timeframe",
    "definition",
    "format_percentage",
    "format_price",
    "format_ratio",
    "format_volume",
    "term",
    "term_bilingual",
    "term_en",
]