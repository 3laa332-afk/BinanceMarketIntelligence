from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.engines.recommendation_engine import RecommendationStatus, TradingRecommendation
from app.financial_terms import (
    format_percentage,
    format_price,
    format_ratio,
    format_volume,
)

log = logging.getLogger(__name__)


class DashboardWidgetType(StrEnum):
    MARKET_OVERVIEW = "market_overview"
    ACTIVE_RECOMMENDATIONS = "active_recommendations"
    PERFORMANCE_SUMMARY = "performance_summary"
    RECENT_ANALYSES = "recent_analyses"
    CONTENT_PIPELINE = "content_pipeline"
    AI_USAGE_STATS = "ai_usage_stats"
    MARKET_SENTIMENT = "market_sentiment"
    LIQUIDITY_HEATMAP = "liquidity_heatmap"
    FUNDING_RATES = "funding_rates"
    OPEN_INTEREST = "open_interest"
    TOP_MOVERS = "top_movers"
    WATCHLIST = "watchlist"


class TimeRange(StrEnum):
    H1 = "1h"
    H4 = "4h"
    H24 = "24h"
    D7 = "7d"
    D30 = "30d"


@dataclass
class DashboardWidget:
    widget_id: str
    widget_type: DashboardWidgetType
    title: str
    title_ar: str
    data: dict[str, Any]
    config: dict[str, Any] = field(default_factory=dict)
    position: dict[str, int] = field(default_factory=dict)
    size: dict[str, int] = field(default_factory=dict)
    refresh_interval_seconds: int = 300
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class DashboardLayout:
    layout_id: str
    name: str
    name_ar: str
    widgets: list[DashboardWidget]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    is_default: bool = False


@dataclass
class MarketSnapshot:
    symbol: str
    price: float
    change_24h: float
    volume_24h: float
    funding_rate: float
    open_interest: float
    oi_change_24h: float
    timestamp: datetime


@dataclass
class PerformanceMetrics:
    total_recommendations: int
    active_recommendations: int
    closed_recommendations: int
    win_rate: float
    avg_risk_reward: float
    total_pnl_pct: float
    avg_holding_time_hours: float
    best_trade_pnl_pct: float
    worst_trade_pnl_pct: float
    sharpe_ratio: float
    profit_factor: float
    max_drawdown_pct: float
    current_streak: int
    longest_win_streak: int
    longest_loss_streak: int


class AIIntelligenceCenter:
    """مركز الذكاء الاصطناعي - لوحة تحكم شاملة للتحليلات والتوصيات."""
    
    def __init__(self):
        self.widgets: dict[str, DashboardWidget] = {}
        self.layouts: dict[str, DashboardLayout] = {}
        self.market_snapshots: dict[str, MarketSnapshot] = {}
        self.recommendation_history: list[TradingRecommendation] = []
        self.analysis_history: list[dict[str, Any]] = []
        self.content_pipeline: list[dict[str, Any]] = []
        self.ai_usage_stats: dict[str, Any] = {}
        
        # إنشاء التخطيط الافتراضي
        self._create_default_layout()
    
    def _create_default_layout(self) -> DashboardLayout:
        layout_id = "default"
        widgets = [
            DashboardWidget(
                widget_id="market_overview",
                widget_type=DashboardWidgetType.MARKET_OVERVIEW,
                title="Market Overview",
                title_ar="نظرة عامة على السوق",
                data={},
                position={"x": 0, "y": 0},
                size={"w": 6, "h": 4},
                refresh_interval_seconds=60,
            ),
            DashboardWidget(
                widget_id="active_recommendations",
                widget_type=DashboardWidgetType.ACTIVE_RECOMMENDATIONS,
                title="Active Recommendations",
                title_ar="التوصيات النشطة",
                data={},
                position={"x": 6, "y": 0},
                size={"w": 6, "h": 4},
                refresh_interval_seconds=120,
            ),
            DashboardWidget(
                widget_id="performance_summary",
                widget_type=DashboardWidgetType.PERFORMANCE_SUMMARY,
                title="Performance Summary",
                title_ar="ملخص الأداء",
                data={},
                position={"x": 0, "y": 4},
                size={"w": 4, "h": 4},
                refresh_interval_seconds=300,
            ),
            DashboardWidget(
                widget_id="recent_analyses",
                widget_type=DashboardWidgetType.RECENT_ANALYSES,
                title="Recent Analyses",
                title_ar="التحليلات الأخيرة",
                data={},
                position={"x": 4, "y": 4},
                size={"w": 4, "h": 4},
                refresh_interval_seconds=300,
            ),
            DashboardWidget(
                widget_id="content_pipeline",
                widget_type=DashboardWidgetType.CONTENT_PIPELINE,
                title="Content Pipeline",
                title_ar="خط إنتاج المحتوى",
                data={},
                position={"x": 8, "y": 4},
                size={"w": 4, "h": 4},
                refresh_interval_seconds=300,
            ),
            DashboardWidget(
                widget_id="ai_usage_stats",
                widget_type=DashboardWidgetType.AI_USAGE_STATS,
                title="AI Usage Statistics",
                title_ar="إحصائيات استخدام الذكاء الاصطناعي",
                data={},
                position={"x": 0, "y": 8},
                size={"w": 4, "h": 3},
                refresh_interval_seconds=600,
            ),
            DashboardWidget(
                widget_id="market_sentiment",
                widget_type=DashboardWidgetType.MARKET_SENTIMENT,
                title="Market Sentiment",
                title_ar="معنويات السوق",
                data={},
                position={"x": 4, "y": 8},
                size={"w": 4, "h": 3},
                refresh_interval_seconds=300,
            ),
            DashboardWidget(
                widget_id="funding_rates",
                widget_type=DashboardWidgetType.FUNDING_RATES,
                title="Funding Rates",
                title_ar="معدلات التمويل",
                data={},
                position={"x": 8, "y": 8},
                size={"w": 4, "h": 3},
                refresh_interval_seconds=300,
            ),
        ]
        
        layout = DashboardLayout(
            layout_id=layout_id,
            name="Default Dashboard",
            name_ar="لوحة التحكم الافتراضية",
            widgets=widgets,
            is_default=True,
        )
        
        self.layouts[layout_id] = layout
        for widget in widgets:
            self.widgets[widget.widget_id] = widget
        
        return layout
    
    def update_market_snapshot(self, snapshot: MarketSnapshot):
        self.market_snapshots[snapshot.symbol] = snapshot
    
    def update_market_snapshots(self, snapshots: list[MarketSnapshot]):
        for snap in snapshots:
            self.market_snapshots[snap.symbol] = snap
    
    def add_recommendation(self, recommendation: TradingRecommendation):
        self.recommendation_history.append(recommendation)
        # Keep last 1000
        if len(self.recommendation_history) > 1000:
            self.recommendation_history = self.recommendation_history[-1000:]
    
    def add_analysis(self, analysis_data: dict[str, Any]):
        self.analysis_history.append({
            **analysis_data,
            "timestamp": datetime.now(UTC),
        })
        if len(self.analysis_history) > 500:
            self.analysis_history = self.analysis_history[-500:]
    
    def add_content_item(self, content_data: dict[str, Any]):
        self.content_pipeline.append({
            **content_data,
            "timestamp": datetime.now(UTC),
        })
        if len(self.content_pipeline) > 200:
            self.content_pipeline = self.content_pipeline[-200:]
    
    def update_ai_usage_stats(self, stats: dict[str, Any]):
        self.ai_usage_stats = stats
    
    def get_market_overview_data(self, time_range: TimeRange = TimeRange.H24) -> dict[str, Any]:
        """بيانات نظرة عامة على السوق."""
        if not self.market_snapshots:
            return {"error": "No market data available"}
        
        symbols = list(self.market_snapshots.keys())
        
        # أفضل وأسوأ أداء
        sorted_by_change = sorted(
            self.market_snapshots.values(),
            key=lambda x: x.change_24h,
            reverse=True
        )
        
        top_gainers = sorted_by_change[:5]
        top_losers = sorted_by_change[-5:]
        
        # إجمالي الحجم
        total_volume = sum(s.volume_24h for s in self.market_snapshots.values())
        
        # متوسط التمويل
        avg_funding = sum(s.funding_rate for s in self.market_snapshots.values()) / len(self.market_snapshots)
        
        return {
            "total_symbols": len(symbols),
            "total_volume_24h": format_volume(total_volume),
            "avg_funding_rate": format_percentage(avg_funding * 100),
            "top_gainers": [
                {
                    "symbol": s.symbol,
                    "price": format_price(s.price),
                    "change": format_percentage(s.change_24h),
                    "volume": format_volume(s.volume_24h),
                }
                for s in top_gainers
            ],
            "top_losers": [
                {
                    "symbol": s.symbol,
                    "price": format_price(s.price),
                    "change": format_percentage(s.change_24h),
                    "volume": format_volume(s.volume_24h),
                }
                for s in top_losers
            ],
            "market_breadth": {
                "advancing": len([s for s in self.market_snapshots.values() if s.change_24h > 0]),
                "declining": len([s for s in self.market_snapshots.values() if s.change_24h < 0]),
                "unchanged": len([s for s in self.market_snapshots.values() if s.change_24h == 0]),
            },
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_active_recommendations_data(self) -> dict[str, Any]:
        """بيانات التوصيات النشطة."""
        active = [r for r in self.recommendation_history if r.status in (RecommendationStatus.ACTIVE, RecommendationStatus.WATCH)]
        
        by_direction = {"long": [], "short": []}
        for rec in active:
            by_direction[rec.direction.value].append({
                "id": rec.recommendation_id,
                "symbol": rec.symbol,
                "entry": f"{format_price(rec.entry_zone.min_price)} - {format_price(rec.entry_zone.max_price)}",
                "stop_loss": format_price(rec.stop_loss),
                "targets": [format_price(tp.price) for tp in rec.take_profits],
                "rr": format_ratio(rec.risk_reward_ratio),
                "confidence": f"{rec.confidence:.0f}%",
                "validity": f"{rec.validity_hours}h",
                "created": rec.created_at.isoformat() if hasattr(rec, 'created_at') else None,
            })
        
        return {
            "total_active": len(active),
            "long_count": len(by_direction["long"]),
            "short_count": len(by_direction["short"]),
            "long_recommendations": by_direction["long"][:10],
            "short_recommendations": by_direction["short"][:10],
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def calculate_performance_metrics(self, time_range: TimeRange = TimeRange.D30) -> PerformanceMetrics:
        """حساب مقاييس الأداء."""
        cutoff = datetime.now(UTC) - self._time_range_to_timedelta(time_range)
        
        relevant = [
            r for r in self.recommendation_history
            if hasattr(r, 'created_at') and r.created_at >= cutoff
        ]
        
        if not relevant:
            return PerformanceMetrics(
                total_recommendations=0,
                active_recommendations=0,
                closed_recommendations=0,
                win_rate=0,
                avg_risk_reward=0,
                total_pnl_pct=0,
                avg_holding_time_hours=0,
                best_trade_pnl_pct=0,
                worst_trade_pnl_pct=0,
                sharpe_ratio=0,
                profit_factor=0,
                max_drawdown_pct=0,
                current_streak=0,
                longest_win_streak=0,
                longest_loss_streak=0,
            )
        
        closed = [r for r in relevant if r.status in (RecommendationStatus.HIT_TP, RecommendationStatus.HIT_SL, RecommendationStatus.PARTIAL)]
        active = [r for r in relevant if r.status in (RecommendationStatus.ACTIVE, RecommendationStatus.WATCH)]
        
        wins = [r for r in closed if r.status == RecommendationStatus.HIT_TP]
        losses = [r for r in closed if r.status == RecommendationStatus.HIT_SL]
        partials = [r for r in closed if r.status == RecommendationStatus.PARTIAL]
        
        win_rate = len(wins) / len(closed) * 100 if closed else 0
        
        # متوسط R:R
        avg_rr = sum(r.risk_reward_ratio for r in relevant) / len(relevant) if relevant else 0
        
        # حساب PnL مبسط
        total_pnl = 0
        pnls = []
        for r in closed:
            if r.status == RecommendationStatus.HIT_TP:
                pnl = r.risk_reward_ratio * r.position_size_pct
            elif r.status == RecommendationStatus.HIT_SL:
                pnl = -r.position_size_pct
            else:
                pnl = 0
            total_pnl += pnl
            pnls.append(pnl)
        
        # Sharp ratio مبسط
        if len(pnls) > 1:
            import statistics
            avg_pnl = statistics.mean(pnls)
            std_pnl = statistics.stdev(pnls) if len(pnls) > 1 else 1
            sharpe = avg_pnl / std_pnl if std_pnl > 0 else 0
        else:
            sharpe = 0
        
        # Profit factor
        gross_profit = sum(p for p in pnls if p > 0)
        gross_loss = abs(sum(p for p in pnls if p < 0))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0
        
        # Max drawdown
        cumulative = 0
        peak = 0
        max_dd = 0
        for pnl in pnls:
            cumulative += pnl
            peak = max(peak, cumulative)
            dd = (peak - cumulative) / peak * 100 if peak > 0 else 0
            max_dd = max(max_dd, dd)
        
        # Streaks
        current_streak = 0
        longest_win = 0
        longest_loss = 0
        temp_win = 0
        temp_loss = 0
        
        for r in closed:
            if r.status == RecommendationStatus.HIT_TP:
                temp_win += 1
                temp_loss = 0
                current_streak = temp_win
            elif r.status == RecommendationStatus.HIT_SL:
                temp_loss += 1
                temp_win = 0
                current_streak = -temp_loss
            
            longest_win = max(longest_win, temp_win)
            longest_loss = max(longest_loss, temp_loss)
        
        return PerformanceMetrics(
            total_recommendations=len(relevant),
            active_recommendations=len(active),
            closed_recommendations=len(closed),
            win_rate=win_rate,
            avg_risk_reward=avg_rr,
            total_pnl_pct=total_pnl,
            avg_holding_time_hours=sum(r.validity_hours for r in closed) / len(closed) if closed else 0,
            best_trade_pnl_pct=max(pnls) if pnls else 0,
            worst_trade_pnl_pct=min(pnls) if pnls else 0,
            sharpe_ratio=sharpe,
            profit_factor=profit_factor,
            max_drawdown_pct=max_dd,
            current_streak=current_streak,
            longest_win_streak=longest_win,
            longest_loss_streak=longest_loss,
        )
    
    def get_performance_data(self, time_range: TimeRange = TimeRange.D30) -> dict[str, Any]:
        metrics = self.calculate_performance_metrics(time_range)
        
        return {
            "total_recommendations": metrics.total_recommendations,
            "active": metrics.active_recommendations,
            "closed": metrics.closed_recommendations,
            "win_rate": f"{metrics.win_rate:.1f}%",
            "avg_rr": format_ratio(metrics.avg_risk_reward),
            "total_pnl": format_percentage(metrics.total_pnl_pct),
            "avg_holding": f"{metrics.avg_holding_time_hours:.1f}h",
            "best_trade": format_percentage(metrics.best_trade_pnl_pct),
            "worst_trade": format_percentage(metrics.worst_trade_pnl_pct),
            "sharpe": f"{metrics.sharpe_ratio:.2f}",
            "profit_factor": f"{metrics.profit_factor:.2f}",
            "max_drawdown": format_percentage(metrics.max_drawdown_pct),
            "current_streak": metrics.current_streak,
            "longest_win_streak": metrics.longest_win_streak,
            "longest_loss_streak": metrics.longest_loss_streak,
            "time_range": time_range.value,
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_recent_analyses_data(self, limit: int = 10) -> dict[str, Any]:
        """بيانات التحليلات الأخيرة."""
        recent = sorted(self.analysis_history, key=lambda x: x.get("timestamp", ""), reverse=True)[:limit]
        
        return {
            "analyses": [
                {
                    "symbol": a.get("symbol", ""),
                    "trend": a.get("trend", ""),
                    "confidence": a.get("confidence", 0),
                    "scenario": a.get("scenario", ""),
                    "timestamp": a.get("timestamp", ""),
                }
                for a in recent
            ],
            "count": len(recent),
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_content_pipeline_data(self) -> dict[str, Any]:
        """بيانات خط إنتاج المحتوى."""
        
        status_counts = {}
        for item in self.content_pipeline:
            status = item.get("status", "unknown")
            status_counts[status] = status_counts.get(status, 0) + 1
        
        recent = sorted(self.content_pipeline, key=lambda x: x.get("timestamp", ""), reverse=True)[:10]
        
        return {
            "total_items": len(self.content_pipeline),
            "by_status": status_counts,
            "recent": [
                {
                    "id": item.get("draft_id", ""),
                    "type": item.get("content_type", ""),
                    "symbol": item.get("symbol", ""),
                    "status": item.get("status", ""),
                    "title": item.get("title", "")[:50],
                }
                for item in recent
            ],
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_ai_usage_data(self) -> dict[str, Any]:
        """بيانات استخدام الذكاء الاصطناعي."""
        return {
            "total_requests": self.ai_usage_stats.get("total_requests", 0),
            "successful": self.ai_usage_stats.get("successful", 0),
            "failed": self.ai_usage_stats.get("failed", 0),
            "by_provider": self.ai_usage_stats.get("by_provider", {}),
            "by_model": self.ai_usage_stats.get("by_model", {}),
            "total_tokens": self.ai_usage_stats.get("total_tokens", 0),
            "avg_latency_ms": self.ai_usage_stats.get("avg_latency_ms", 0),
            "cost_estimate_usd": self.ai_usage_stats.get("cost_estimate_usd", 0),
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_market_sentiment_data(self) -> dict[str, Any]:
        """بيانات معنويات السوق."""
        if not self.market_snapshots:
            return {"error": "No market data"}
        
        bullish = len([s for s in self.market_snapshots.values() if s.change_24h > 2])
        bearish = len([s for s in self.market_snapshots.values() if s.change_24h < -2])
        neutral = len(self.market_snapshots) - bullish - bearish
        
        avg_funding = sum(s.funding_rate for s in self.market_snapshots.values()) / len(self.market_snapshots)
        
        return {
            "sentiment": "bullish" if bullish > bearish else "bearish" if bearish > bullish else "neutral",
            "bullish_count": bullish,
            "bearish_count": bearish,
            "neutral_count": neutral,
            "avg_funding_rate": format_percentage(avg_funding * 100),
            "funding_sentiment": "longs_pay" if avg_funding > 0 else "shorts_pay",
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_funding_rates_data(self, limit: int = 20) -> dict[str, Any]:
        """بيانات معدلات التمويل."""
        sorted_by_funding = sorted(
            self.market_snapshots.values(),
            key=lambda x: abs(x.funding_rate),
            reverse=True
        )[:limit]
        
        return {
            "rates": [
                {
                    "symbol": s.symbol,
                    "rate": format_percentage(s.funding_rate * 100),
                    "direction": "longs_pay" if s.funding_rate > 0 else "shorts_pay",
                    "oi": format_volume(s.open_interest),
                    "oi_change": format_percentage(s.oi_change_24h),
                }
                for s in sorted_by_funding
            ],
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def get_widget_data(self, widget_type: DashboardWidgetType, **kwargs) -> dict[str, Any]:
        """الحصول على بيانات ويدجت محدد."""
        handlers = {
            DashboardWidgetType.MARKET_OVERVIEW: self.get_market_overview_data,
            DashboardWidgetType.ACTIVE_RECOMMENDATIONS: self.get_active_recommendations_data,
            DashboardWidgetType.PERFORMANCE_SUMMARY: self.get_performance_data,
            DashboardWidgetType.RECENT_ANALYSES: self.get_recent_analyses_data,
            DashboardWidgetType.CONTENT_PIPELINE: self.get_content_pipeline_data,
            DashboardWidgetType.AI_USAGE_STATS: self.get_ai_usage_data,
            DashboardWidgetType.MARKET_SENTIMENT: self.get_market_sentiment_data,
            DashboardWidgetType.FUNDING_RATES: self.get_funding_rates_data,
        }
        
        handler = handlers.get(widget_type)
        if handler:
            return handler(**kwargs)
        return {"error": f"No handler for widget type {widget_type.value}"}
    
    def refresh_all_widgets(self):
        """تحديث جميع الويدجتس."""
        for widget in self.widgets.values():
            widget.data = self.get_widget_data(widget.widget_type)
            widget.last_updated = datetime.now(UTC)
    
    def get_dashboard_data(self, layout_id: str = "default") -> dict[str, Any]:
        """الحصول على بيانات لوحة التحكم الكاملة."""
        layout = self.layouts.get(layout_id)
        if not layout:
            return {"error": "Layout not found"}
        
        # تحديث البيانات
        self.refresh_all_widgets()
        
        return {
            "layout_id": layout.layout_id,
            "name": layout.name,
            "name_ar": layout.name_ar,
            "widgets": [
                {
                    "widget_id": w.widget_id,
                    "type": w.widget_type.value,
                    "title": w.title,
                    "title_ar": w.title_ar,
                    "data": w.data,
                    "config": w.config,
                    "position": w.position,
                    "size": w.size,
                    "last_updated": w.last_updated.isoformat(),
                }
                for w in layout.widgets
            ],
            "timestamp": datetime.now(UTC).isoformat(),
        }
    
    def create_custom_layout(
        self,
        name: str,
        name_ar: str,
        widget_configs: list[dict[str, Any]],
    ) -> DashboardLayout:
        """إنشاء تخطيط مخصص."""
        layout_id = uuid.uuid4().hex[:12]
        widgets = []
        
        for i, wc in enumerate(widget_configs):
            widget = DashboardWidget(
                widget_id=uuid.uuid4().hex[:12],
                widget_type=DashboardWidgetType(wc["type"]),
                title=wc.get("title", ""),
                title_ar=wc.get("title_ar", ""),
                data={},
                config=wc.get("config", {}),
                position=wc.get("position", {"x": 0, "y": i * 4}),
                size=wc.get("size", {"w": 6, "h": 4}),
                refresh_interval_seconds=wc.get("refresh_interval", 300),
            )
            widgets.append(widget)
            self.widgets[widget.widget_id] = widget
        
        layout = DashboardLayout(
            layout_id=layout_id,
            name=name,
            name_ar=name_ar,
            widgets=widgets,
        )
        
        self.layouts[layout_id] = layout
        return layout
    
    def _time_range_to_timedelta(self, time_range: TimeRange) -> timedelta:
        mapping = {
            TimeRange.H1: timedelta(hours=1),
            TimeRange.H4: timedelta(hours=4),
            TimeRange.H24: timedelta(hours=24),
            TimeRange.D7: timedelta(days=7),
            TimeRange.D30: timedelta(days=30),
        }
        return mapping.get(time_range, timedelta(days=30))
    
    def export_for_api(self) -> dict[str, Any]:
        """تصدير البيانات للاستخدام في API."""
        return {
            "market_overview": self.get_market_overview_data(),
            "active_recommendations": self.get_active_recommendations_data(),
            "performance": self.get_performance_data(),
            "recent_analyses": self.get_recent_analyses_data(),
            "content_pipeline": self.get_content_pipeline_data(),
            "ai_usage": self.get_ai_usage_data(),
            "market_sentiment": self.get_market_sentiment_data(),
            "funding_rates": self.get_funding_rates_data(),
            "timestamp": datetime.now(UTC).isoformat(),
        }


def create_ai_intelligence_center() -> AIIntelligenceCenter:
    return AIIntelligenceCenter()


__all__ = [
    "AIIntelligenceCenter",
    "DashboardLayout",
    "DashboardWidget",
    "DashboardWidgetType",
    "MarketSnapshot",
    "PerformanceMetrics",
    "TimeRange",
    "create_ai_intelligence_center",
]