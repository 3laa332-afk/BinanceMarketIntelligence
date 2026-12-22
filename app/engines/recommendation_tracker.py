from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.engines.recommendation_engine import (
    RecommendationStatus,
    TradeDirection,
    TradingRecommendation,
)
from app.financial_terms import (
    format_percentage,
    format_price,
    format_ratio,
)

log = logging.getLogger(__name__)


class PriceEventType(StrEnum):
    ENTRY_HIT = "entry_hit"
    STOP_LOSS_HIT = "stop_loss_hit"
    TAKE_PROFIT_HIT = "take_profit_hit"
    PARTIAL_FILL = "partial_fill"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    MANUAL_CLOSE = "manual_close"


@dataclass
class PriceEvent:
    event_id: str
    recommendation_id: str
    event_type: PriceEventType
    price: float
    timestamp: datetime
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class RecommendationPerformance:
    recommendation_id: str
    symbol: str
    direction: TradeDirection
    entry_price: float
    stop_loss: float
    take_profits: list[dict[str, Any]]
    status: RecommendationStatus
    created_at: datetime
    closed_at: datetime | None = None
    entry_hit_at: datetime | None = None
    events: list[PriceEvent] = field(default_factory=list)
    realized_pnl_pct: float = 0.0
    unrealized_pnl_pct: float = 0.0
    max_favorable_pct: float = 0.0
    max_adverse_pct: float = 0.0
    holding_time_hours: float = 0.0
    entry_fill_price: float | None = None
    exit_price: float | None = None
    tp_hits: list[int] = field(default_factory=list)
    sl_hit: bool = False


class RecommendationTracker:
    """متتبع أداء التوصيات - يراقب التوصيات من الإنشاء للإغلاق."""
    
    def __init__(self):
        self.tracked: dict[str, RecommendationPerformance] = {}
        self.price_history: dict[str, list[dict[str, Any]]] = {}
        self.closed_history: list[RecommendationPerformance] = []
    
    def start_tracking(self, recommendation: TradingRecommendation) -> RecommendationPerformance:
        """بدء تتبع توصية جديدة."""
        perf = RecommendationPerformance(
            recommendation_id=recommendation.recommendation_id,
            symbol=recommendation.symbol,
            direction=recommendation.direction,
            entry_price=(recommendation.entry_zone.min_price + recommendation.entry_zone.max_price) / 2,
            stop_loss=recommendation.stop_loss,
            take_profits=[
                {"level": tp.level, "price": tp.price, "percentage": tp.percentage, "rr": tp.risk_reward_ratio}
                for tp in recommendation.take_profits
            ],
            status=recommendation.status,
            created_at=recommendation.created_at if hasattr(recommendation, 'created_at') else datetime.now(UTC),
        )
        
        self.tracked[recommendation.recommendation_id] = perf
        log.info("Started tracking recommendation %s (%s %s)", recommendation.recommendation_id, recommendation.symbol, recommendation.direction.value)
        
        return perf
    
    def update_price(self, symbol: str, price: float, timestamp: datetime | None = None):
        """تحديث السعر ومراجعة التوصيات المفتوحة."""
        if timestamp is None:
            timestamp = datetime.now(UTC)
        
        # حفظ التاريخ السعري
        if symbol not in self.price_history:
            self.price_history[symbol] = []
        self.price_history[symbol].append({"price": price, "timestamp": timestamp})
        
        # الاحتفاظ بآخر 1000 نقطة
        if len(self.price_history[symbol]) > 1000:
            self.price_history[symbol] = self.price_history[symbol][-1000:]
        
        # مراجعة التوصيات المفتوحة لهذا الرمز
        for perf in self.tracked.values():
            if perf.symbol == symbol and perf.status in (RecommendationStatus.WATCH, RecommendationStatus.ACTIVE):
                self._check_price_events(perf, price, timestamp)
    
    def _check_price_events(self, perf: RecommendationPerformance, price: float, timestamp: datetime):
        """فحص أحداث السعر لتوصية."""
        direction = perf.direction
        is_long = direction == TradeDirection.LONG
        
        # تحديث PnL غير المحقق
        if perf.entry_fill_price:
            if is_long:
                perf.unrealized_pnl_pct = (price - perf.entry_fill_price) / perf.entry_fill_price * 100
                perf.max_favorable_pct = max(perf.max_favorable_pct, perf.unrealized_pnl_pct)
                perf.max_adverse_pct = min(perf.max_adverse_pct, perf.unrealized_pnl_pct)
            else:
                perf.unrealized_pnl_pct = (perf.entry_fill_price - price) / perf.entry_fill_price * 100
                perf.max_favorable_pct = max(perf.max_favorable_pct, perf.unrealized_pnl_pct)
                perf.max_adverse_pct = min(perf.max_adverse_pct, perf.unrealized_pnl_pct)
        
        # فحص دخول المنطقة
        if perf.status == RecommendationStatus.WATCH and not perf.entry_hit_at:
            if is_long and price <= perf.entry_price * 1.001 and price >= perf.entry_price * 0.999:
                perf.status = RecommendationStatus.ACTIVE
                perf.entry_hit_at = timestamp
                perf.entry_fill_price = price
                self._add_event(perf, PriceEventType.ENTRY_HIT, price, timestamp)
                log.info("Entry hit for %s at %s", perf.recommendation_id, format_price(price))
        
        # إذا كانت نشطة، فحص الوقف والأهداف
        if perf.status == RecommendationStatus.ACTIVE and perf.entry_fill_price:
            # فحص وقف الخسارة
            if is_long and price <= perf.stop_loss or not is_long and price >= perf.stop_loss:
                self._close_recommendation(perf, PriceEventType.STOP_LOSS_HIT, price, timestamp, "Stop loss hit")
                return
            
            # فحص أهداف الربح
            for tp in perf.take_profits:
                tp_level = tp["level"]
                tp_price = tp["price"]
                
                if tp_level in perf.tp_hits:
                    continue
                
                tp_hit = (is_long and price >= tp_price) or (not is_long and price <= tp_price)
                
                if tp_hit:
                    perf.tp_hits.append(tp_level)
                    self._add_event(perf, PriceEventType.TAKE_PROFIT_HIT, price, timestamp, {"tp_level": tp_level})
                    log.info("TP%d hit for %s at %s", tp_level, perf.recommendation_id, format_price(price))
                    
                    # إذا كان TP الأخير، أغلق التوصية
                    if tp_level == len(perf.take_profits):
                        self._close_recommendation(perf, PriceEventType.TAKE_PROFIT_HIT, price, timestamp, f"TP{tp_level} hit (final)")
                    else:
                        # جزءي
                        self._add_event(perf, PriceEventType.PARTIAL_FILL, price, timestamp, {"tp_level": tp_level})
    
    def _close_recommendation(self, perf: RecommendationPerformance, event_type: PriceEventType, price: float, timestamp: datetime, reason: str):
        """إغلاق توصية."""
        perf.status = RecommendationStatus.HIT_TP if event_type == PriceEventType.TAKE_PROFIT_HIT else RecommendationStatus.HIT_SL
        perf.closed_at = timestamp
        perf.exit_price = price
        perf.holding_time_hours = (timestamp - perf.entry_hit_at).total_seconds() / 3600 if perf.entry_hit_at else 0
        
        # حساب PnL المحقق
        if perf.entry_fill_price:
            if perf.direction == TradeDirection.LONG:
                perf.realized_pnl_pct = (price - perf.entry_fill_price) / perf.entry_fill_price * 100
            else:
                perf.realized_pnl_pct = (perf.entry_fill_price - price) / perf.entry_fill_price * 100
        
        self._add_event(perf, event_type, price, timestamp, {"reason": reason})
        
        # نقل للمحفوظات
        del self.tracked[perf.recommendation_id]
        self.closed_history.append(perf)
        
        log.info("Closed %s: %s at %s, PnL: %s%%", perf.recommendation_id, reason, format_price(price), format_percentage(perf.realized_pnl_pct))
    
    def _add_event(self, perf: RecommendationPerformance, event_type: PriceEventType, price: float, timestamp: datetime, details: dict[str, Any]):
        event = PriceEvent(
            event_id=uuid.uuid4().hex[:8],
            recommendation_id=perf.recommendation_id,
            event_type=event_type,
            price=price,
            timestamp=timestamp,
            details=details,
        )
        perf.events.append(event)
    
    def manual_close(self, recommendation_id: str, price: float, timestamp: datetime | None = None, reason: str = "Manual close"):
        """إغلاق يدوي لتوصية."""
        if timestamp is None:
            timestamp = datetime.now(UTC)
        
        perf = self.tracked.get(recommendation_id)
        if perf:
            self._close_recommendation(perf, PriceEventType.MANUAL_CLOSE, price, timestamp, reason)
    
    def cancel_recommendation(self, recommendation_id: str, timestamp: datetime | None = None):
        """إلغاء توصية."""
        if timestamp is None:
            timestamp = datetime.now(UTC)
        
        perf = self.tracked.get(recommendation_id)
        if perf:
            perf.status = RecommendationStatus.CANCELLED
            perf.closed_at = timestamp
            self._add_event(perf, PriceEventType.CANCELLED, perf.entry_price, timestamp, {})
            
            del self.tracked[perf.recommendation_id]
            self.closed_history.append(perf)
    
    def expire_recommendation(self, recommendation_id: str, timestamp: datetime | None = None):
        """انتهاء صلاحية توصية."""
        if timestamp is None:
            timestamp = datetime.now(UTC)
        
        perf = self.tracked.get(recommendation_id)
        if perf:
            perf.status = RecommendationStatus.EXPIRED
            perf.closed_at = timestamp
            self._add_event(perf, PriceEventType.EXPIRED, perf.entry_price, timestamp, {})
            
            del self.tracked[perf.recommendation_id]
            self.closed_history.append(perf)
    
    def get_performance(self, recommendation_id: str) -> RecommendationPerformance | None:
        """الحصول على أداء توصية."""
        if recommendation_id in self.tracked:
            return self.tracked[recommendation_id]
        for perf in self.closed_history:
            if perf.recommendation_id == recommendation_id:
                return perf
        return None
    
    def get_active_performances(self) -> list[RecommendationPerformance]:
        """الحصول على التوصيات النشطة."""
        return [p for p in self.tracked.values() if p.status in (RecommendationStatus.WATCH, RecommendationStatus.ACTIVE)]
    
    def get_closed_performances(self, limit: int | None = None) -> list[RecommendationPerformance]:
        """الحصول على التوصيات المغلقة."""
        closed = sorted(self.closed_history, key=lambda x: x.closed_at or datetime.min, reverse=True)
        return closed[:limit] if limit else closed
    
    def get_symbol_performance(self, symbol: str) -> list[RecommendationPerformance]:
        """الحصول على أداء رمز محدد."""
        results = []
        for perf in self.tracked.values():
            if perf.symbol == symbol:
                results.append(perf)
        for perf in self.closed_history:
            if perf.symbol == symbol:
                results.append(perf)
        return sorted(results, key=lambda x: x.created_at, reverse=True)
    
    def calculate_statistics(self, time_range: timedelta | None = None) -> dict[str, Any]:
        """حساب إحصائيات الأداء."""
        cutoff = datetime.now(UTC) - time_range if time_range else None
        
        all_performances = list(self.tracked.values()) + self.closed_history
        if cutoff:
            all_performances = [p for p in all_performances if p.created_at >= cutoff]
        
        if not all_performances:
            return {"total": 0, "message": "No data"}
        
        closed = [p for p in all_performances if p.closed_at]
        active = [p for p in all_performances if not p.closed_at]
        
        wins = [p for p in closed if p.realized_pnl_pct > 0]
        losses = [p for p in closed if p.realized_pnl_pct < 0]
        breakeven = [p for p in closed if p.realized_pnl_pct == 0]
        
        win_rate = len(wins) / len(closed) * 100 if closed else 0
        
        avg_win = sum(p.realized_pnl_pct for p in wins) / len(wins) if wins else 0
        avg_loss = sum(p.realized_pnl_pct for p in losses) / len(losses) if losses else 0
        
        total_pnl = sum(p.realized_pnl_pct for p in closed)
        
        # Profit factor
        gross_profit = sum(p.realized_pnl_pct for p in wins)
        gross_loss = abs(sum(p.realized_pnl_pct for p in losses))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
        
        # متوسط R:R المحقق
        avg_rr = sum(p.take_profits[0]["rr"] for p in closed) / len(closed) if closed else 0
        
        # متوسط وقت الاحتفاظ
        avg_holding = sum(p.holding_time_hours for p in closed) / len(closed) if closed else 0
        
        # أفضل/أسوأ صفقة
        best_trade = max(closed, key=lambda x: x.realized_pnl_pct) if closed else None
        worst_trade = min(closed, key=lambda x: x.realized_pnl_pct) if closed else None
        
        # توزيع TP hits
        tp_distribution = {1: 0, 2: 0, 3: 0}
        for p in closed:
            for tp in p.tp_hits:
                tp_distribution[tp] = tp_distribution.get(tp, 0) + 1
        
        # الأداء حسب الاتجاه
        long_perf = [p for p in closed if p.direction == TradeDirection.LONG]
        short_perf = [p for p in closed if p.direction == TradeDirection.SHORT]
        
        long_wr = len([p for p in long_perf if p.realized_pnl_pct > 0]) / len(long_perf) * 100 if long_perf else 0
        short_wr = len([p for p in short_perf if p.realized_pnl_pct > 0]) / len(short_perf) * 100 if short_perf else 0
        
        return {
            "total_recommendations": len(all_performances),
            "active": len(active),
            "closed": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": len(breakeven),
            "win_rate": f"{win_rate:.1f}%",
            "avg_win_pct": format_percentage(avg_win),
            "avg_loss_pct": format_percentage(avg_loss),
            "total_pnl_pct": format_percentage(total_pnl),
            "profit_factor": f"{profit_factor:.2f}" if profit_factor != float('inf') else "∞",
            "avg_risk_reward": format_ratio(avg_rr),
            "avg_holding_hours": f"{avg_holding:.1f}h",
            "best_trade": {
                "id": best_trade.recommendation_id if best_trade else None,
                "symbol": best_trade.symbol if best_trade else None,
                "pnl": format_percentage(best_trade.realized_pnl_pct) if best_trade else None,
            },
            "worst_trade": {
                "id": worst_trade.recommendation_id if worst_trade else None,
                "symbol": worst_trade.symbol if worst_trade else None,
                "pnl": format_percentage(worst_trade.realized_pnl_pct) if worst_trade else None,
            },
            "tp_distribution": tp_distribution,
            "by_direction": {
                "long": {"count": len(long_perf), "win_rate": f"{long_wr:.1f}%"},
                "short": {"count": len(short_perf), "win_rate": f"{short_wr:.1f}%"},
            },
            "time_range": str(time_range) if time_range else "all_time",
            "generated_at": datetime.now(UTC).isoformat(),
        }
    
    def get_equity_curve(self, time_range: timedelta | None = None) -> list[dict[str, Any]]:
        """منحنى الأسهم (Equity Curve)."""
        cutoff = datetime.now(UTC) - time_range if time_range else None
        
        closed = [p for p in self.closed_history if p.closed_at]
        if cutoff:
            closed = [p for p in closed if p.closed_at >= cutoff]
        
        closed.sort(key=lambda x: x.closed_at or datetime.min)
        
        equity = 0
        curve = []
        for p in closed:
            equity += p.realized_pnl_pct
            curve.append({
                "timestamp": p.closed_at.isoformat() if p.closed_at else None,
                "recommendation_id": p.recommendation_id,
                "symbol": p.symbol,
                "pnl_pct": p.realized_pnl_pct,
                "cumulative_pct": equity,
            })
        
        return curve
    
    def get_monthly_returns(self) -> dict[str, float]:
        """العوائد الشهرية."""
        from collections import defaultdict
        
        monthly = defaultdict(float)
        for p in self.closed_history:
            if p.closed_at:
                key = p.closed_at.strftime("%Y-%m")
                monthly[key] += p.realized_pnl_pct
        
        return dict(sorted(monthly.items()))
    
    def export_performance_report(self) -> dict[str, Any]:
        """تصدير تقرير أداء شامل."""
        return {
            "statistics_all_time": self.calculate_statistics(),
            "statistics_30d": self.calculate_statistics(timedelta(days=30)),
            "statistics_7d": self.calculate_statistics(timedelta(days=7)),
            "equity_curve": self.get_equity_curve(),
            "monthly_returns": self.get_monthly_returns(),
            "active_recommendations": [
                {
                    "id": p.recommendation_id,
                    "symbol": p.symbol,
                    "direction": p.direction.value,
                    "entry": format_price(p.entry_fill_price) if p.entry_fill_price else "pending",
                    "current_pnl": format_percentage(p.unrealized_pnl_pct),
                    "max_favorable": format_percentage(p.max_favorable_pct),
                    "max_adverse": format_percentage(p.max_adverse_pct),
                    "tp_hits": p.tp_hits,
                }
                for p in self.get_active_performances()
            ],
            "recent_closed": [
                {
                    "id": p.recommendation_id,
                    "symbol": p.symbol,
                    "direction": p.direction.value,
                    "status": p.status.value,
                    "pnl": format_percentage(p.realized_pnl_pct),
                    "holding": f"{p.holding_time_hours:.1f}h",
                    "closed_at": p.closed_at.isoformat() if p.closed_at else None,
                }
                for p in self.get_closed_performances(20)
            ],
            "generated_at": datetime.now(UTC).isoformat(),
        }


def create_recommendation_tracker() -> RecommendationTracker:
    return RecommendationTracker()


__all__ = [
    "PriceEvent",
    "PriceEventType",
    "RecommendationPerformance",
    "RecommendationTracker",
    "create_recommendation_tracker",
]