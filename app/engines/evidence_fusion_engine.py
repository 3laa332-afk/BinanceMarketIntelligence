from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from datetime import UTC, datetime
from itertools import pairwise
from statistics import median
from typing import Any
from uuid import uuid4

from app.models.intelligence import (
    INTELLIGENCE_CALCULATION_VERSION,
    EducationalScore,
    EvidenceAvailability,
    EvidenceDirection,
    EvidenceItem,
    EvidenceRelation,
    SymbolIntelligenceReport,
    TradeFlowGroupContext,
)

CALCULATION_VERSION = INTELLIGENCE_CALCULATION_VERSION
_SOURCE_TIME_UNSET = object()
CATEGORIES = (
    "activity",
    "flow",
    "large_trades",
    "derivatives",
    "liquidity",
    "spot_futures",
    "execution",
    "risks",
)
MARKET_AR = {"spot": "فوري", "futures": "عقود", "combined": "السوقان"}
METRIC_AR = {
    "price_change_pct": "تغير السعر",
    "quote_volume": "حجم التداول",
    "trade_rate": "معدل الصفقات",
    "delta": "صافي تدفق الصفقات",
    "cvd": "التدفق التراكمي للصفقات",
    "funding_rate": "معدل التمويل",
    "open_interest_change_pct_5m": "تغير الفائدة المفتوحة",
    "spread_bps": "فارق أفضل سعرين",
    "imbalance": "اختلال دفتر الأوامر",
    "basis_pct": "فارق السعر بين الفوري والعقود",
}


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        timestamp = float(value) / 1000 if float(value) > 10_000_000_000 else float(value)
        try:
            return datetime.fromtimestamp(timestamp, UTC)
        except (ValueError, OSError):
            return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _compact(value: float) -> tuple[float, str]:
    absolute = abs(value)
    if absolute >= 1_000_000_000:
        return value / 1_000_000_000, " مليار"
    if absolute >= 1_000_000:
        return value / 1_000_000, " مليون"
    if absolute >= 1_000:
        return value / 1_000, " ألف"
    return value, ""


def _format(value: float | None, unit: str | None = None, *, scale: float = 1.0) -> str:
    if value is None:
        return "غير متاح"
    shown = value * scale
    compact, magnitude = _compact(shown) if unit == "USDT" else (shown, "")
    suffix = " ".join(part for part in (magnitude.strip(), unit) if part)
    if compact == 0 or abs(compact) < 0.00005:
        number = "0.0000"
    elif unit == "USDT":
        number = f"{compact:+,.2f}"
    elif unit == "%":
        number = f"{compact:+,.4f}"
    else:
        number = f"{compact:+,.2f}"
    return f"{number} {suffix}".strip()


def _window_label(seconds: Any) -> str:
    value = _number(seconds)
    if not value:
        return "النافذة الحية"
    if value >= 60 and value % 60 == 0:
        minutes = int(value // 60)
        return f"{minutes} دقيقة" if minutes != 1 else "دقيقة واحدة"
    return f"{int(value)} ثانية"


class EvidenceFusionEngine:
    """Read-only educational fusion of existing runtime outputs."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self.reports_requested = 0
        self.reports_generated = 0
        self.reports_failed = 0
        self.reports_deduplicated = 0
        self.total_latency = 0.0
        self.last_report_time: datetime | None = None
        self._cache: dict[tuple[str, str, str, str], SymbolIntelligenceReport] = {}

    def _trade_window_price_change(
        self, market: str, symbol: str, seconds: int
    ) -> tuple[float | None, datetime | None]:
        trade_flow = getattr(self.runtime, "trade_flow", None)
        trades = getattr(trade_flow, "trades", {}).get((market, symbol), ())
        cutoff = datetime.now(UTC).timestamp() - seconds
        selected = [
            trade
            for trade in trades
            if trade.event_time.timestamp() >= cutoff and trade.price > 0
        ]
        if len(selected) < 2 or selected[0].price <= 0:
            return None, None
        change = (selected[-1].price / selected[0].price - 1) * 100
        return change, selected[-1].event_time

    def _trade_window_significance(
        self,
        market: str,
        symbol: str,
        seconds: int,
        delta_value: float | None,
    ) -> dict[str, Any]:
        trade_flow = getattr(self.runtime, "trade_flow", None)
        trades = list(getattr(trade_flow, "trades", {}).get((market, symbol), ()))
        now = datetime.now(UTC)
        cutoff = now.timestamp() - seconds
        current = [trade for trade in trades if trade.event_time.timestamp() >= cutoff]
        returns_bps = [
            abs((right.price / left.price - 1) * 10_000)
            for left, right in pairwise(current)
            if left.price > 0
        ]
        rolling_noise: float | None = None
        if len(returns_bps) >= 5:
            center = median(returns_bps)
            rolling_noise = 1.4826 * median(
                abs(value - center) for value in returns_bps
            )

        historical: list[float] = []
        for bucket_index in range(1, 15):
            bucket_end = now.timestamp() - bucket_index * seconds
            bucket_start = bucket_end - seconds
            bucket = [
                trade
                for trade in trades
                if bucket_start <= trade.event_time.timestamp() < bucket_end
            ]
            if not bucket:
                continue
            historical.append(
                sum(
                    trade.quote_quantity
                    if trade.side == "buy"
                    else -trade.quote_quantity
                    for trade in bucket
                )
            )
        baseline_ready = len(historical) >= 5
        delta_baseline: float | None = None
        delta_mad: float | None = None
        robust_z: float | None = None
        delta_significant: bool | None = None
        reason = "خط أساس التدفق غير جاهز."
        if baseline_ready:
            magnitudes = [abs(value) for value in historical]
            delta_baseline = median(magnitudes)
            delta_mad = median(abs(value - delta_baseline) for value in magnitudes)
            threshold = delta_baseline + 3 * delta_mad
            if delta_value is not None:
                robust_z = (
                    0.6745 * (abs(delta_value) - delta_baseline) / delta_mad
                    if delta_mad
                    else None
                )
                delta_significant = abs(delta_value) > threshold
                reason = (
                    "تجاوز Delta خط الأساس الديناميكي."
                    if delta_significant
                    else "Delta دون خط الدلالة الديناميكي."
                )
        return {
            "rolling_noise_bps": rolling_noise,
            "delta_baseline": delta_baseline,
            "delta_mad": delta_mad,
            "delta_robust_z": robust_z,
            "delta_significant": delta_significant,
            "delta_significance_reason": reason,
            "baseline_ready": baseline_ready,
        }

    def _live_tick_size_bps(
        self, market: str, symbol: str, price: float | None
    ) -> float | None:
        manager = getattr(self.runtime, "orderbooks", None)
        book = manager.get(market, symbol) if manager and hasattr(manager, "get") else None
        if (
            not book
            or book.status != "synchronized"
            or not book.last_update_at
            or not price
            or (datetime.now(UTC) - book.last_update_at).total_seconds()
            > self.runtime.settings.stale_after_seconds
        ):
            return None
        levels = sorted({*book.bids.keys(), *book.asks.keys()})
        differences = [
            float(right - left)
            for left, right in pairwise(levels)
            if right > left
        ]
        tick_size = min(differences) if differences else None
        return tick_size / price * 10_000 if tick_size else None

    def _source_policy(
        self, metric: str, state: dict[str, Any]
    ) -> tuple[float, float]:
        settings = self.runtime.settings
        global_stale = float(settings.stale_after_seconds)
        ranking = float(getattr(settings, "ranking_refresh_seconds", 60))
        rest_poll = float(getattr(settings, "rest_poll_seconds", 30))
        if metric in {"price_change_pct", "quote_volume"}:
            return ranking, max(global_stale, ranking * 2)
        if metric in {"trade_rate", "delta", "cvd"}:
            return 1.0, global_stale
        if metric in {"spread_bps", "imbalance"}:
            expected = (
                0.2 if state.get("last_book_source") == "websocket" else ranking
            )
            return expected, max(global_stale, expected * 2)
        if metric == "funding_rate":
            return 1.0, global_stale
        if metric == "open_interest_change_pct_5m":
            return rest_poll, max(global_stale, rest_poll * 2)
        return ranking, max(global_stale, ranking * 2)

    def _item(
        self,
        *,
        symbol: str,
        market: str,
        category: str,
        metric: str,
        value: Any,
        unit: str | None,
        state: dict[str, Any],
        source: str,
        group: str,
        explanation: str,
        direction: EvidenceDirection = EvidenceDirection.UNCLEAR,
        relation: EvidenceRelation = EvidenceRelation.INSUFFICIENT,
        window: str | None = None,
        baseline: float | None = None,
        deviation: float | None = None,
        readiness: str | None = None,
        display_scale: float = 1.0,
        source_event_time: Any = _SOURCE_TIME_UNSET,
        comparison_window: str | None = None,
        comparison_value: float | None = None,
        window_compatible: bool | None = None,
        window_mismatch_reason: str | None = None,
        expected_update_interval: float | None = None,
        stale_after: float | None = None,
        significance: dict[str, Any] | None = None,
    ) -> EvidenceItem:
        now = datetime.now(UTC)
        event_time = _as_utc(
            state.get("last_update") or state.get("event_time")
            if source_event_time is _SOURCE_TIME_UNSET
            else source_event_time
        )
        freshness = max(0.0, (now - event_time).total_seconds()) if event_time else None
        numeric = _number(value)
        source_stale_after = float(
            stale_after or self.runtime.settings.stale_after_seconds
        )
        normalized_readiness = readiness or "ready"
        if normalized_readiness == "not_subscribed":
            availability = EvidenceAvailability.NOT_SUBSCRIBED
        elif normalized_readiness in {"warming_up", "collecting", "partial"} and numeric is None:
            availability = EvidenceAvailability.WARMING_UP
        elif numeric is None or freshness is None:
            availability = EvidenceAvailability.UNAVAILABLE
        elif freshness > source_stale_after:
            availability = EvidenceAvailability.STALE
        else:
            availability = EvidenceAvailability.AVAILABLE

        quality: float | None = None
        if availability == EvidenceAvailability.AVAILABLE:
            freshness_quality = max(
                0.0, 100.0 * (1.0 - freshness / source_stale_after)
            )
            readiness_factor = 1.0 if normalized_readiness in {"ready", "available"} else 0.75
            coverage_factor = 1.0
            if metric == "trade_rate":
                sample = _number(state.get("trade_rate_sample_seconds"))
                full_window = _number(state.get("trade_rate_window_seconds"))
                if sample is not None and full_window:
                    coverage_factor = min(1.0, sample / full_window)
            quality = round(freshness_quality * readiness_factor * coverage_factor, 2)

        strength = (
            min(100.0, abs(deviation) * 20.0)
            if deviation is not None
            else min(100.0, abs((numeric or 0.0) * (100 if unit == "%" else 1)))
        )
        safe_relation = (
            relation
            if availability == EvidenceAvailability.AVAILABLE
            else EvidenceRelation.INSUFFICIENT
        )
        market_label = MARKET_AR.get(market, market)
        display_name = f"{METRIC_AR.get(metric, metric)} — {market_label}"
        if window:
            display_name += f" — {window}"
        evidence_readiness = normalized_readiness
        if availability == EvidenceAvailability.UNAVAILABLE and evidence_readiness in {
            "ready",
            "available",
        }:
            evidence_readiness = "warming_up"
        sample_status = (
            "ready"
            if availability == EvidenceAvailability.AVAILABLE
            else "stale"
            if availability == EvidenceAvailability.STALE
            else "warming_up"
            if availability == EvidenceAvailability.WARMING_UP
            else "incomplete"
        )
        freshness_status = (
            "قديم ومستبعد من القراءة"
            if availability == EvidenceAvailability.STALE
            else "غير متاح"
            if freshness is None
            else "حديث"
            if (
                expected_update_interval is None
                or freshness <= expected_update_interval + 0.5
            )
            else "متأخر"
        )
        valid_for_reading = (
            availability == EvidenceAvailability.AVAILABLE
            and freshness_status == "حديث"
        )
        if availability == EvidenceAvailability.STALE:
            evidence_readiness = "stale"
            sample_status = "stale"
        elif availability == EvidenceAvailability.NOT_SUBSCRIBED:
            evidence_readiness = "not_subscribed"
            sample_status = "not_subscribed"
        elif normalized_readiness == "source_disconnected":
            evidence_readiness = "source_disconnected"
            sample_status = "unavailable"
        elif normalized_readiness == "no_recent_events":
            evidence_readiness = "no_recent_events"
            sample_status = "no_recent_events"
        elif freshness_status == "متأخر":
            evidence_readiness = "delayed"
            sample_status = "delayed"
        if (
            safe_relation
            in {EvidenceRelation.CONFIRMS, EvidenceRelation.CONTRADICTS}
            and freshness_status != "حديث"
        ):
            safe_relation = EvidenceRelation.INSUFFICIENT
            window_compatible = False
            window_mismatch_reason = (
                "العينة الزمنية متأخرة، لذلك لا تُستخدم لتأكيد العلاقة أو معارضتها."
            )
            explanation = (
                "العينة الزمنية متأخرة، لذلك لا تُستخدم لتأكيد العلاقة أو معارضتها."
            )
        if window_compatible is True and availability != EvidenceAvailability.AVAILABLE:
            window_compatible = False
            window_mismatch_reason = (
                "النافذة متطابقة حسابيًا، لكن المصدر متأخر أو غير متاح."
            )
            safe_relation = EvidenceRelation.INSUFFICIENT
        return EvidenceItem(
            evidence_id=f"{market}:{symbol}:{metric}:{window or 'current'}",
            evidence_group_id=group,
            correlation_group=group,
            symbol=symbol,
            market_type=market,
            category=category,
            metric_name=metric,
            display_name_ar=display_name,
            raw_value=numeric,
            formatted_value=_format(numeric, unit, scale=display_scale),
            unit=unit,
            baseline_value=baseline,
            deviation=deviation,
            window=window,
            comparison_window=comparison_window,
            comparison_value=comparison_value,
            window_compatible=window_compatible,
            window_mismatch_reason=window_mismatch_reason,
            **(significance or {}),
            observed_at=now,
            source_event_time=event_time,
            freshness_seconds=freshness,
            readiness=evidence_readiness,
            engine_status="running",
            sample_status=sample_status,
            evidence_status=availability.value,
            source_status=normalized_readiness,
            valid_for_reading=valid_for_reading,
            wait_can_improve=normalized_readiness
            in {"warming_up", "collecting", "partial", "no_recent_events", "source_disconnected"},
            availability=availability,
            expected_update_interval=expected_update_interval,
            stale_after=source_stale_after,
            age_ratio=(
                round(freshness / expected_update_interval, 4)
                if freshness is not None and expected_update_interval
                else None
            ),
            freshness_status=freshness_status,
            quality=quality,
            strength=strength,
            direction=direction,
            relation_to_observed_move=safe_relation,
            explanation_ar=explanation,
            limitation_ar="",
            source_name=source,
            source_reference=f"runtime.latest[{market},{symbol}].{metric}",
            calculation_version=CALCULATION_VERSION,
        )

    @staticmethod
    def _synchronize_trade_flow_groups(items: list[EvidenceItem]) -> None:
        groups: dict[str, dict[str, EvidenceItem]] = {}
        for item in items:
            if item.metric_name in {"delta", "cvd"}:
                groups.setdefault(item.evidence_group_id, {})[item.metric_name] = item
        for rows in groups.values():
            delta = rows.get("delta")
            cvd = rows.get("cvd")
            if delta is None:
                continue
            prior = delta.group_context
            context = TradeFlowGroupContext(
                delta_significant=delta.delta_significant,
                delta_baseline_ready=bool(delta.baseline_ready),
                delta_direction=delta.direction,
                delta_window=delta.window,
                cvd_direction=cvd.direction if cvd else EvidenceDirection.UNCLEAR,
                cvd_window=cvd.window if cvd else None,
                freshness=delta.freshness_status,
                snapshot_generated_at=prior.snapshot_generated_at if prior else None,
                window_start=prior.window_start if prior else None,
                window_end=prior.window_end if prior else None,
                first_trade_time=prior.first_trade_time if prior else None,
                last_trade_time=prior.last_trade_time if prior else None,
            )
            delta.group_context = context
            if cvd is None:
                continue
            cvd.group_context = context
            cvd.delta_significant = delta.delta_significant
            cvd.baseline_ready = delta.baseline_ready
            cvd.delta_baseline = delta.delta_baseline
            cvd.delta_mad = delta.delta_mad
            cvd.delta_robust_z = delta.delta_robust_z
            cvd.delta_significance_reason = delta.delta_significance_reason
            if delta.freshness_status != "حديث" or cvd.freshness_status != "حديث":
                delta.relation_to_observed_move = EvidenceRelation.INSUFFICIENT
                cvd.relation_to_observed_move = EvidenceRelation.INSUFFICIENT
                delta.explanation_ar = (
                    "العينة الزمنية متأخرة، لذلك لا تُستخدم لتأكيد العلاقة أو معارضتها."
                )
                cvd.explanation_ar = "المصدر متأخر ومستبعد من العلاقة الحالية."
            elif (
                delta.delta_significant is True
                and delta.raw_value is not None
                and cvd.raw_value is not None
            ):
                if (delta.raw_value > 0) == (cvd.raw_value > 0):
                    cvd.explanation_ar = (
                        f"Delta في {delta.window} "
                        f"{'موجب' if delta.raw_value > 0 else 'سالب'} ومعتبر، وCVD منذ بدء "
                        f"الجلسة {'موجب' if cvd.raw_value > 0 else 'سالب'} أيضًا؛ يتفق "
                        "الاتجاهان وصفيًا، لكنهما يغطيان أفقين مختلفين ولا يقارنان عدديًا مباشرة."
                    )
                else:
                    cvd.explanation_ar = (
                        f"Delta في {delta.window} معتبر واتجاهه "
                        f"{'موجب' if delta.raw_value > 0 else 'سالب'}، بينما CVD منذ بدء "
                        f"الجلسة {'موجب' if cvd.raw_value > 0 else 'سالب'}؛ اختلاف الأفقين "
                        "يوصف فقط ولا يُعامل كتعارض مستقل."
                    )

    def _source_readiness(
        self,
        market: str,
        symbol: str,
        metric: str,
        numeric: float | None,
        source_time: Any,
        state: dict[str, Any],
    ) -> str | None:
        deep_metrics = {"trade_rate", "delta", "cvd"}
        advanced_metrics = {"imbalance"}
        deep_symbols = getattr(self.runtime, "deep_symbols", {})
        advanced_symbols = getattr(self.runtime, "advanced_symbols", {})
        if (
            metric in deep_metrics
            and market in deep_symbols
            and symbol not in set(deep_symbols.get(market, ()))
        ):
            return "not_subscribed"
        if (
            metric in advanced_metrics
            and market in advanced_symbols
            and symbol not in set(advanced_symbols.get(market, ()))
        ):
            return "not_subscribed"

        if metric in deep_metrics | advanced_metrics:
            ws = getattr(self.runtime, "ws", None)
            if ws is not None:
                suffix = "@aggTrade" if metric in deep_metrics else "@depth"
                subscribed_channels = [
                    channel
                    for channel, streams in ws.subscriptions.items()
                    if any(
                        stream.startswith(f"{symbol.lower()}{suffix}")
                        for stream in streams
                    )
                ]
                if subscribed_channels and not any(
                    ws.connections.get(channel, False)
                    for channel in subscribed_channels
                ):
                    return "source_disconnected"

        if numeric is None:
            return "warming_up" if source_time is not None else "no_recent_events"
        if source_time is None:
            return "no_recent_events"
        if metric == "trade_rate" and state.get(
            "trade_rate_ready", state.get("rate_ready")
        ) is False:
            return "warming_up"
        return None

    def collect(self, symbol: str, requested_market: str) -> list[EvidenceItem]:
        symbol = symbol.upper()
        markets = ("spot", "futures") if requested_market == "combined" else (requested_market,)
        items: list[EvidenceItem] = []
        for market in markets:
            state = self.runtime.latest.get((market, symbol), {})
            move = _number(state.get("price_change_pct"))
            trade_window_seconds = int(
                _number(state.get("trade_rate_window_seconds")) or 60
            )
            window_move, window_move_time = self._trade_window_price_change(
                market, symbol, trade_window_seconds
            )
            move_direction = (
                EvidenceDirection.UPWARD
                if move is not None and move > 0
                else EvidenceDirection.DOWNWARD
                if move is not None and move < 0
                else EvidenceDirection.NEUTRAL
            )
            live_window = _window_label(state.get("trade_rate_window_seconds"))
            timing_now = datetime.now(UTC)
            snapshot_time = _as_utc(state.get("trade_flow_snapshot_at"))
            flow_window_start = _as_utc(state.get("trade_flow_window_start"))
            flow_window_end = _as_utc(state.get("trade_flow_window_end"))
            flow_first_trade = _as_utc(state.get("trade_flow_first_trade_time"))
            flow_last_trade = _as_utc(state.get("trade_flow_last_trade_time"))
            raw_last_trade = _as_utc(state.get("last_trade_time"))
            trade_timing: dict[str, Any] = {
                "last_market_event_age_seconds": (
                    max(0.0, (timing_now - raw_last_trade).total_seconds())
                    if raw_last_trade
                    else None
                ),
                "window_end_age_seconds": (
                    max(0.0, (timing_now - flow_window_end).total_seconds())
                    if flow_window_end
                    else None
                ),
                "snapshot_age_seconds": (
                    max(0.0, (timing_now - snapshot_time).total_seconds())
                    if snapshot_time
                    else None
                ),
                "group_context": TradeFlowGroupContext(
                    delta_window=live_window,
                    cvd_window="منذ بدء جلسة النظام",
                    snapshot_generated_at=snapshot_time,
                    window_start=flow_window_start,
                    window_end=flow_window_end,
                    first_trade_time=flow_first_trade,
                    last_trade_time=flow_last_trade,
                ),
            }
            specs = (
                ("price_change_pct", "activity", "%", f"{market}:price", "24 ساعة"),
                ("quote_volume", "activity", "USDT", f"{market}:activity", "24 ساعة"),
                ("trade_rate", "activity", "صفقة/ث", f"{market}:activity", live_window),
                ("delta", "flow", "USDT", f"{market}:trade_flow", live_window),
                (
                    "cvd",
                    "flow",
                    "USDT",
                    f"{market}:trade_flow",
                    "منذ بدء جلسة النظام",
                ),
                ("funding_rate", "derivatives", "%", "futures:funding", "دورة التمويل الحالية"),
                ("open_interest_change_pct_5m", "derivatives", "%", "futures:oi", "5 دقائق"),
                ("spread_bps", "liquidity", "نقطة أساس", f"{market}:spread", "الآن"),
                ("imbalance", "liquidity", None, f"{market}:imbalance", "الآن"),
            )
            for metric, category, unit, group, window in specs:
                if market == "spot" and category == "derivatives":
                    continue
                value = state.get(metric)
                numeric = _number(value)
                direction = move_direction if metric == "price_change_pct" else EvidenceDirection.UNCLEAR
                if metric in {"delta", "cvd", "imbalance"} and numeric is not None:
                    direction = (
                        EvidenceDirection.BUYING_PRESSURE
                        if numeric > 0
                        else EvidenceDirection.SELLING_PRESSURE
                        if numeric < 0
                        else EvidenceDirection.NEUTRAL
                    )
                relation = EvidenceRelation.NEUTRAL
                explanation = {
                    "delta": "صافي ضغط الصفقات العدوانية داخل النافذة.",
                    "cvd": "التدفق التراكمي من صفقات المصدر نفسه.",
                    "price_change_pct": "حركة السعر المرصودة خلال نافذة القياس.",
                    "quote_volume": "حجم التداول الاسمي خلال نافذة القياس.",
                    "trade_rate": "معدل وصول الصفقات داخل النافذة الحية.",
                    "funding_rate": "معدل التمويل الخام محول إلى نسبة مئوية للعرض.",
                    "open_interest_change_pct_5m": "تغير الفائدة المفتوحة خلال خمس دقائق.",
                    "spread_bps": "الفارق بين أفضل سعر شراء وبيع.",
                    "imbalance": "اختلال السيولة القريبة في دفتر الأوامر.",
                }[metric]
                source_time = (
                    state.get("ticker_last_update")
                    if metric in {"price_change_pct", "quote_volume"}
                    else state.get("trade_flow_window_end") or state.get("last_trade_time")
                    if metric in {"trade_rate", "delta", "cvd"}
                    else state.get("last_book_time") or state.get("last_depth_time")
                    if metric in {"spread_bps", "imbalance"}
                    else state.get("funding_last_update")
                    if metric == "funding_rate"
                    else state.get("oi_last_update") or state.get("last_rest_update")
                    if metric == "open_interest_change_pct_5m"
                    else None
                )
                comparison_window = None
                comparison_value = None
                window_compatible = None
                mismatch_reason = None
                significance: dict[str, Any] | None = None
                if metric == "delta":
                    comparison_window = live_window
                    comparison_value = window_move
                    source_is_fresh = (
                        window_move_time is not None
                        and source_time is not None
                        and abs((window_move_time - _as_utc(source_time)).total_seconds())
                        <= 5
                    )
                    window_compatible = window_move is not None and source_is_fresh
                    significance = self._trade_window_significance(
                        market,
                        symbol,
                        trade_window_seconds,
                        numeric,
                    )
                    significance.update(trade_timing)
                    price_move_bps = (
                        window_move * 100 if window_move is not None else None
                    )
                    spread_value = _number(state.get("spread_bps"))
                    book_time = _as_utc(
                        state.get("last_book_time") or state.get("last_depth_time")
                    )
                    _, book_stale_after = self._source_policy("spread_bps", state)
                    spread_is_live = bool(
                        book_time
                        and (datetime.now(UTC) - book_time).total_seconds()
                        <= book_stale_after
                    )
                    live_spread = spread_value if spread_is_live else None
                    price_for_tick = _number(state.get("price"))
                    tick_bps = self._live_tick_size_bps(
                        market, symbol, price_for_tick
                    )
                    candidates = [
                        (label, candidate)
                        for label, candidate in (
                            ("السبريد الحالي", live_spread),
                            ("حجم tick بالنسبة للسعر", tick_bps),
                            (
                                "MAD القوي لعوائد الصفقات",
                                significance["rolling_noise_bps"],
                            ),
                        )
                        if candidate is not None
                    ]
                    if candidates:
                        floor_reason, noise_floor = max(
                            candidates, key=lambda row: row[1]
                        )
                        floor_reason = f"أكبر مكوّن متاح هو {floor_reason}."
                    else:
                        noise_floor = 0.01
                        floor_reason = (
                            "لا تتوفر microstructure حديثة؛ استُخدم حد تقني أدنى "
                            "0.01 نقطة أساس مع قيد بيانات واضح."
                        )
                    price_significant = (
                        abs(price_move_bps) > noise_floor + 1e-9
                        if price_move_bps is not None
                        else None
                    )
                    significance.update(
                        {
                            "price_move_bps": price_move_bps,
                            "spread_bps": live_spread,
                            "tick_size_bps": tick_bps,
                            "price_noise_floor_bps": noise_floor,
                            "price_move_significant": price_significant,
                            "significance_reason": floor_reason,
                            "delta_value_usdt": numeric,
                        }
                    )
                    baseline_ready = bool(significance["baseline_ready"])
                    delta_significant = significance["delta_significant"] is True
                    if (
                        window_compatible
                        and numeric is not None
                        and price_significant
                        and delta_significant
                        and baseline_ready
                    ):
                        relation = (
                            EvidenceRelation.CONFIRMS
                            if (window_move > 0) == (numeric > 0)
                            else EvidenceRelation.CONTRADICTS
                        )
                        explanation = (
                            f"Delta خلال {live_window} مع تغير سعر في النافذة نفسها "
                            f"قدره {_format(window_move, '%')}."
                        )
                    elif window_compatible and price_significant is False and delta_significant:
                        relation = EvidenceRelation.INSUFFICIENT
                        explanation = (
                            "تدفق معتبر بينما السعر شبه ثابت داخل نطاق الضوضاء؛ "
                            "قد يعكس امتصاصًا محتملًا، لكن لا يثبت الامتصاص دون "
                            "أدلة دفتر أوامر."
                        )
                    elif window_compatible and price_significant and baseline_ready and not delta_significant:
                        relation = EvidenceRelation.INSUFFICIENT
                        explanation = "حركة سعر معتبرة دون تدفق كافٍ للتأكيد."
                    elif window_compatible and not baseline_ready:
                        relation = EvidenceRelation.INSUFFICIENT
                        explanation = (
                            "العلاقة غير مصنفة حتى يكتمل خط أساس التدفق."
                        )
                    elif (
                        window_compatible
                        and price_significant is False
                        and baseline_ready
                        and not delta_significant
                    ):
                        relation = EvidenceRelation.INSUFFICIENT
                        explanation = "لا توجد حركة أو تدفق كافيان للتصنيف."
                    else:
                        relation = EvidenceRelation.INSUFFICIENT
                        mismatch_reason = (
                            "لا تتوفر حركة سعر حديثة من صفقات النافذة نفسها؛ "
                            "تغير 24 ساعة غير متوافق مع Delta اللحظي."
                        )
                        if move is not None and numeric is not None:
                            explanation = (
                                f"السعر {'مرتفع' if move > 0 else 'منخفض'} خلال 24 ساعة، "
                                f"بينما Delta {'موجب' if numeric > 0 else 'سالب'} في "
                                f"{live_window}. النافذتان مختلفتان، لذلك لا يُصنف ذلك "
                                "كتباعد مؤكد."
                            )
                elif metric == "cvd":
                    significance = dict(trade_timing)
                    relation = EvidenceRelation.INSUFFICIENT
                    comparison_window = "منذ بدء جلسة النظام"
                    window_compatible = False
                    mismatch_reason = (
                        "CVD تراكمي منذ بدء الجلسة، بينما Delta يستخدم نافذة متحركة."
                    )
                    delta_value = _number(state.get("delta"))
                    delta_significance = self._trade_window_significance(
                        market,
                        symbol,
                        trade_window_seconds,
                        delta_value,
                    )
                    if (
                        delta_significance["delta_significant"] is True
                        and delta_value is not None
                        and numeric is not None
                        and (
                        delta_value > 0
                        )
                        != (numeric > 0)
                    ):
                        explanation = (
                            f"ظهر ضغط {'شراء' if delta_value > 0 else 'بيع'} محدود في "
                            f"{live_window}، بينما يبقى التدفق التراكمي "
                            f"{'موجبًا' if numeric > 0 else 'سالبًا'}؛ أي تغير لحظي "
                            "داخل سياق تدفق مختلف."
                        )
                    elif delta_value is not None and numeric is not None:
                        explanation = (
                            "CVD تراكمي منذ بدء جلسة النظام ولا يُقارن عدديًا مباشرة "
                            "بـDelta الدقيقة. Delta الحالي غير مثبت الدلالة، لذلك لا "
                            "يُصنف اختلاف الإشارة على أنه مهم."
                        )
                elif metric == "imbalance":
                    relation = EvidenceRelation.NEUTRAL
                readiness = self._source_readiness(
                    market,
                    symbol,
                    metric,
                    numeric,
                    source_time,
                    state,
                )
                expected_interval, metric_stale_after = self._source_policy(metric, state)
                items.append(
                    self._item(
                        symbol=symbol,
                        market=market,
                        category=category,
                        metric=metric,
                        value=value,
                        unit=unit,
                        state=state,
                        source="runtime_live_state",
                        group=group,
                        explanation=explanation,
                        direction=direction,
                        relation=relation,
                        window=window,
                        readiness=readiness,
                        display_scale=100.0 if metric == "funding_rate" else 1.0,
                        source_event_time=source_time,
                        comparison_window=comparison_window,
                        comparison_value=comparison_value,
                        window_compatible=window_compatible,
                        window_mismatch_reason=mismatch_reason,
                        expected_update_interval=expected_interval,
                        stale_after=metric_stale_after,
                        significance=significance,
                    )
                )

        if requested_market == "combined":
            pair = self.runtime.spot_futures.analyze(symbol)
            basis = pair.get("basis", {}) if isinstance(pair, dict) else {}
            basis_value = basis.get("basis_pct")
            basis_readiness = basis.get("readiness")
            spot_basis_time = _as_utc(basis.get("spot_event_time"))
            futures_basis_time = _as_utc(basis.get("futures_event_time"))
            basis_time = (
                max(spot_basis_time, futures_basis_time)
                if spot_basis_time and futures_basis_time
                else spot_basis_time
                or futures_basis_time
                or _as_utc(basis.get("updated_at") or basis.get("calculated_at"))
            )
            pair_state = {"last_update": basis_time}
            items.append(
                self._item(
                    symbol=symbol,
                    market="combined",
                    category="spot_futures",
                    metric="basis_pct",
                    value=basis_value,
                    unit="%",
                    state=pair_state,
                    source="spot_futures_engine",
                    group="cross_market:basis",
                    explanation="مقارنة سعرية مستقلة بين العقود والسوق الفوري؛ لا تعتمد على جاهزية تحليل السبق والتأخر.",
                    readiness=basis_readiness,
                    window="الآن",
                    relation=EvidenceRelation.NEUTRAL,
                    expected_update_interval=float(
                        getattr(self.runtime.settings, "ranking_refresh_seconds", 60)
                    ),
                    stale_after=float(
                        getattr(
                            getattr(self.runtime.spot_futures, "basis", None),
                            "rest_stale_seconds",
                            self.runtime.settings.stale_after_seconds,
                        )
                    ),
                )
            )
        self._synchronize_trade_flow_groups(items)
        return self._deduplicate(items)

    @staticmethod
    def _deduplicate(items: list[EvidenceItem]) -> list[EvidenceItem]:
        """Retain raw evidence while ensuring each independent group scores once."""
        representatives: set[str] = set()
        for item in items:
            key = item.evidence_group_id
            if (
                key in representatives
                and item.availability == EvidenceAvailability.AVAILABLE
                and item.freshness_status == "حديث"
                and item.metric_name in {"cvd", "basis_bps"}
            ):
                item.relation_to_observed_move = EvidenceRelation.NOT_APPLICABLE
                item.limitation_ar = "معروض للتتبع، لكنه لا يُعد دليلًا مستقلًا إضافيًا."
            else:
                representatives.add(key)
        return items

    @staticmethod
    def _score(
        key: str,
        label: str,
        evidence: list[EvidenceItem],
        mode: str = "clarity",
    ) -> EducationalScore:
        expected = len(evidence)
        available_all = [
            item for item in evidence if item.valid_for_reading
        ]
        eligible = [
            item
            for item in available_all
            if item.relation_to_observed_move != EvidenceRelation.NOT_APPLICABLE
        ]
        groups = {item.evidence_group_id for item in eligible}
        coverage = 100.0 * len(available_all) / expected if expected else 0.0
        qualities = [item.quality for item in eligible if item.quality is not None]
        mean_quality = sum(qualities) / len(qualities) if qualities else None
        confirms = sum(
            item.relation_to_observed_move == EvidenceRelation.CONFIRMS
            for item in eligible
        )
        contradicts = sum(
            item.relation_to_observed_move == EvidenceRelation.CONTRADICTS
            for item in eligible
        )
        alignment = (
            "مختلط"
            if confirms and contradicts
            else "متوافق"
            if confirms
            else "متعارض"
            if contradicts
            else "غير قابل للمقارنة"
        )
        if not eligible:
            return EducationalScore(
                key=key,
                label_ar=label,
                readiness="unavailable" if not available_all else "partial",
                explanation_ar="غير محسوبة لعدم توفر دليل مستقل صالح.",
                independent_groups=0,
                coverage=round(coverage, 2),
                quality=mean_quality,
                not_computed_reason_ar="المصادر المطلوبة غير متاحة أو ما زالت تجمع العينات.",
                evidence_alignment=alignment,
            )
        if mode == "quality":
            values = qualities
            scoring_items = [item for item in eligible if item.quality is not None]
        elif mode == "conflict":
            values = [
                100.0
                if item.relation_to_observed_move == EvidenceRelation.CONTRADICTS
                else 0.0
                for item in eligible
            ]
            scoring_items = eligible
        else:
            values = []
            scoring_items = []
        observed_strength: float | None = None
        observed_label = "غير محسوبة"
        if mode == "clarity":
            if key == "spot_futures":
                basis = next(
                    (item for item in available_all if item.metric_name == "basis_pct"),
                    None,
                )
                if basis and basis.raw_value is not None:
                    observed_strength = abs(float(basis.raw_value))
                    observed_label = (
                        "منخفضة"
                        if observed_strength < 0.1
                        else "متوسطة"
                        if observed_strength < 0.5
                        else "مرتفعة"
                    )
            elif key == "derivatives":
                funding = next(
                    (item for item in available_all if item.metric_name == "funding_rate"),
                    None,
                )
                if funding and funding.raw_value is not None:
                    observed_strength = abs(float(funding.raw_value) * 100)
                    observed_label = (
                        "منخفضة"
                        if observed_strength < 0.03
                        else "متوسطة"
                        if observed_strength < 0.1
                        else "مرتفعة"
                    )
            elif key == "flow":
                deltas = [
                    item
                    for item in available_all
                    if item.metric_name == "delta"
                    and item.freshness_status == "حديث"
                ]
                if not deltas:
                    observed_label = "غير محسوبة"
                elif not any(item.baseline_ready for item in deltas):
                    observed_label = "خط الأساس غير جاهز"
                elif not any(item.delta_significant for item in deltas):
                    observed_label = "محدودة"
                else:
                    observed_label = "جزئية" if coverage < 100 else "معتبرة"
            elif key == "liquidity":
                observed_label = "جزئية" if available_all else "غير محسوبة"
            elif key == "activity":
                baselined = [
                    item
                    for item in available_all
                    if item.baseline_value is not None or item.deviation is not None
                ]
                if baselined:
                    observed_strength = sum(item.strength for item in baselined) / len(
                        baselined
                    )
                    observed_label = (
                        "منخفضة"
                        if observed_strength < 33
                        else "متوسطة"
                        if observed_strength < 67
                        else "مرتفعة"
                    )
        if not values:
            semantic_breakdown = [
                {
                    "evidence_id": item.evidence_id,
                    "price_move_significant": item.price_move_significant,
                    "delta_significant": item.delta_significant,
                    "noise_floor_bps": item.price_noise_floor_bps,
                    "baseline_ready": item.baseline_ready,
                }
                for item in eligible
                if item.metric_name == "delta"
            ]
            return EducationalScore(
                key=key,
                label_ar=label,
                readiness="partial",
                explanation_ar=(
                    "التغطية وجودة المصادر محسوبتان، أما قوة الحالة فتحتاج baseline صالحًا."
                    if key == "activity"
                    else "التغطية والجودة منفصلتان عن شدة الحالة المرصودة."
                ),
                independent_groups=len(groups),
                coverage=round(coverage, 2),
                quality=mean_quality,
                breakdown=semantic_breakdown,
                not_computed_reason_ar=(
                    "لا يتوفر baseline أو قياس شذوذ صالح للنشاط."
                    if key == "activity"
                    else None
                ),
                evidence_alignment=alignment,
                observed_strength=(
                    round(observed_strength, 4)
                    if observed_strength is not None
                    else None
                ),
                observed_strength_label_ar=observed_label,
            )
        base = sum(values) / len(values)
        value = base if mode in {"quality", "conflict"} else base * coverage / 100
        breakdown = [
            {
                "evidence_id": item.evidence_id,
                "label_ar": item.display_name_ar,
                "contribution": round(part / len(values) * (coverage / 100 if mode == "clarity" else 1), 4),
                "reason_ar": "دليل مستقل متاح" if item.quality is not None else "الجودة غير محسوبة",
            }
            for item, part in zip(scoring_items, values, strict=True)
        ]
        return EducationalScore(
            key=key,
            label_ar=label,
            value=round(value, 2),
            readiness="ready" if coverage == 100 else "partial",
            explanation_ar=(
                f"{len(groups)} مجموعة أدلة مستقلة؛ التغطية {coverage:.0f}%، "
                "ولا تُمنح البيانات المفقودة نقاطًا، دون إعادة توزيع وزن المفقود."
            ),
            breakdown=breakdown,
            independent_groups=len(groups),
            coverage=round(coverage, 2),
            quality=round(mean_quality, 2) if mean_quality is not None else None,
            evidence_alignment=alignment,
            observed_strength=(
                round(observed_strength, 4) if observed_strength is not None else None
            ),
            observed_strength_label_ar=observed_label,
        )

    @staticmethod
    def _dynamic_text(
        evidence: list[EvidenceItem],
    ) -> tuple[str, list[str], list[str], list[str], list[str]]:
        available = [item for item in evidence if item.valid_for_reading]
        missing = [item for item in evidence if not item.valid_for_reading]
        limitations = [
            f"{item.display_name_ar}: "
            f"{'قديم ومستبعد من القراءة' if item.availability == EvidenceAvailability.STALE else 'العينة غير مكتملة'}."
            for item in missing
        ]
        risks: list[str] = []
        monitors: list[str] = []
        invalidations: list[str] = []
        def find(metric: str, market: str | None = None) -> EvidenceItem | None:
            return next(
                (
                    item
                    for item in evidence
                    if item.metric_name == metric
                    and (market is None or item.market_type == market)
                ),
                None,
            )

        summary_parts: list[str] = []
        for market in ("spot", "futures"):
            price = find("price_change_pct", market)
            if price and price.availability == EvidenceAvailability.AVAILABLE:
                summary_parts.append(
                    f"تغير 24 ساعة في سوق {MARKET_AR[market]}: {price.formatted_value}."
                )
        futures_delta = find("delta", "futures")
        futures_cvd = find("cvd", "futures")
        if futures_delta and futures_delta.availability == EvidenceAvailability.AVAILABLE:
            summary_parts.append(
                f"Delta العقود في {futures_delta.window}: {futures_delta.formatted_value}."
            )
            if futures_delta.price_move_significant is False:
                summary_parts.append(
                    "تغير سعر النافذة داخل نطاق الضوضاء أو السبريد."
                )
            if futures_delta.baseline_ready is False:
                summary_parts.append(
                    "لا تُصنف علاقة Delta بالسعر حتى يكتمل خط أساس التدفق."
                )
            sign = "الموجب" if (futures_delta.raw_value or 0) > 0 else "السالب"
            monitors.append(
                f"هل يستمر Delta {sign} في النافذة التالية أم ينعكس؟"
            )
        if futures_cvd and futures_cvd.availability == EvidenceAvailability.AVAILABLE:
            summary_parts.append(
                f"CVD العقود {futures_cvd.window}: {futures_cvd.formatted_value}."
            )
            monitors.append(
                "هل يبدأ CVD التراكمي بالتعافي أم يستمر في اتجاهه الحالي؟"
            )
        spot_flow = find("delta", "spot")
        if not spot_flow or spot_flow.availability != EvidenceAvailability.AVAILABLE:
            summary_parts.append("تدفق Spot غير حديث ومستبعد من المقارنة الحية.")
            monitors.append("انتظر تدفق Spot حديثًا قبل مقارنة تدفق السوقين.")
        spot_volume = find("quote_volume", "spot")
        futures_volume = find("quote_volume", "futures")
        if (
            spot_volume
            and futures_volume
            and spot_volume.availability == EvidenceAvailability.AVAILABLE
            and futures_volume.availability == EvidenceAvailability.AVAILABLE
            and spot_volume.raw_value is not None
            and futures_volume.raw_value is not None
        ):
            dominant = "العقود" if futures_volume.raw_value > spot_volume.raw_value else "الفوري"
            summary_parts.append(f"حجم 24 ساعة أكثر تركّزًا في سوق {dominant}.")
        basis = find("basis_pct")
        if basis and basis.availability == EvidenceAvailability.AVAILABLE:
            summary_parts.append(f"فارق السعر الحالي: {basis.formatted_value}.")
            monitors.append(
                "هل يبقى خصم العقود أم ينكمش؟"
                if (basis.raw_value or 0) < 0
                else "هل تبقى علاوة العقود أم تنكمش؟"
            )
        oi = find("open_interest_change_pct_5m", "futures")
        if not oi or oi.availability != EvidenceAvailability.AVAILABLE:
            summary_parts.append("عينة تغير OI لخمس دقائق غير مكتملة.")
            monitors.append("انتظر اكتمال تغير OI لخمس دقائق.")
        imbalance_missing = any(
            item.metric_name == "imbalance"
            and item.availability != EvidenceAvailability.AVAILABLE
            for item in evidence
        )
        if imbalance_missing:
            summary_parts.append(
                "بيانات Depth وImbalance وSlippage غير مكتملة."
            )
            monitors.append(
                "انتظر Depth وImbalance وSlippage قبل تقييم التنفيذ كاملًا."
            )
        if any(
            item.metric_name == "delta"
            and item.window_compatible is False
            and item.raw_value is not None
            for item in evidence
        ):
            summary_parts.append(
                "لا تُصنف علاقة تغير 24 ساعة مع Delta اللحظي كتباعد لأن النوافذ مختلفة."
            )
        summary = " ".join(summary_parts) or (
            "المصادر المطلوبة غير مكتملة، لذلك لا تتوفر قراءة تعليمية قابلة للمقارنة."
        )
        if missing:
            summary += " لا تكفي التغطية الحالية لتحديد العامل المسيطر بدقة."
        for item in available:
            if item.metric_name in {"delta", "cvd", "basis_pct"}:
                invalidations.append(
                    f"انعكاس {item.display_name_ar} يضعف القراءة الحالية."
                )
        relational = [
            item
            for item in available
            if item.relation_to_observed_move
            in {EvidenceRelation.CONFIRMS, EvidenceRelation.CONTRADICTS}
        ]
        if not relational:
            invalidations = [
                (
                    "لا توجد قراءة مكتملة حاليًا لإبطالها؛ أعد التقييم بعد وصول عينات "
                    "حديثة واكتمال المصادر."
                )
            ]
        return summary, risks, limitations, monitors, invalidations

    @staticmethod
    def _invariant_violations(report: SymbolIntelligenceReport) -> list[str]:
        all_items = (
            report.supporting_evidence
            + report.contradicting_evidence
            + report.neutral_evidence
            + report.missing_evidence
        )
        available = [
            item for item in all_items if item.valid_for_reading
        ]
        available_ids = {item.evidence_id for item in available}
        missing_ids = {item.evidence_id for item in report.missing_evidence}
        violations: list[str] = []
        if available and not {item.evidence_group_id for item in available if item.evidence_group_id}:
            violations.append("available_evidence_without_independent_groups")
        if report.data_completeness > 0 and all(score.coverage == 0 for score in report.scores):
            violations.append("positive_completeness_with_zero_axis_coverage")
        positive_quality = [item.quality for item in available if item.quality and item.quality > 0]
        if report.data_quality == 0 and positive_quality:
            violations.append("zero_report_quality_with_positive_source_quality")
        if any(score.value == 100 and score.coverage == 0 for score in report.scores):
            violations.append("perfect_score_with_zero_coverage")
        if available_ids & missing_ids:
            violations.append("evidence_classified_as_available_and_missing")
        if any(
            item.availability == EvidenceAvailability.AVAILABLE
            and item.freshness_seconds is not None
            and item.stale_after is not None
            and item.freshness_seconds > item.stale_after
            for item in all_items
        ):
            violations.append("available_evidence_exceeds_freshness_policy")
        return violations

    def generate(
        self,
        symbol: str,
        requested_market: str = "combined",
        *,
        force_rebuild: bool = False,
    ) -> SymbolIntelligenceReport:
        started = time.perf_counter()
        self.reports_requested += 1
        try:
            evidence = self.collect(symbol, requested_market)
            available = [e for e in evidence if e.valid_for_reading]
            missing = [e for e in evidence if not e.valid_for_reading]
            valid = [
                e for e in available if e.relation_to_observed_move != EvidenceRelation.NOT_APPLICABLE
            ]
            completeness = round(100 * len(available) / max(1, len(evidence)), 2)
            completeness_breakdown = {
                "required_sources": len(evidence),
                "available_sources": len(available),
                "collecting_samples": sum(
                    item.source_status
                    in {"warming_up", "collecting", "partial", "no_recent_events"}
                    for item in evidence
                ),
                "not_subscribed_deep_analysis": sum(
                    item.availability == EvidenceAvailability.NOT_SUBSCRIBED
                    for item in evidence
                ),
                "delayed_or_stale": sum(
                    item.availability == EvidenceAvailability.STALE
                    or item.freshness_status == "متأخر"
                    for item in evidence
                ),
                "source_disconnected": sum(
                    item.source_status == "source_disconnected" for item in evidence
                ),
                "not_required_for_scope": 0,
                "waiting_can_improve": any(item.wait_can_improve for item in evidence),
            }
            completeness_explanation = [
                f"المصادر الصالحة للقراءة: {len(available)} من أصل {len(evidence)} مصدرًا مطلوبًا لهذا النطاق.",
            ]
            if completeness_breakdown["collecting_samples"]:
                completeness_explanation.append(
                    f"{completeness_breakdown['collecting_samples']} مصدرًا يجمع عينات أو ينتظر أحداثًا حديثة؛ يمكن أن يرفع الانتظار اكتمالها."
                )
            if completeness_breakdown["not_subscribed_deep_analysis"]:
                completeness_explanation.append(
                    f"{completeness_breakdown['not_subscribed_deep_analysis']} مصدرًا غير مشترك في التحليل العميق؛ الانتظار وحده لن يكمله."
                )
            if completeness_breakdown["delayed_or_stale"]:
                completeness_explanation.append(
                    f"{completeness_breakdown['delayed_or_stale']} مصدرًا متأخرًا أو قديمًا ومستبعدًا من القراءة الحالية."
                )
            if completeness_breakdown["source_disconnected"]:
                completeness_explanation.append(
                    f"{completeness_breakdown['source_disconnected']} مصدرًا غير متصل حاليًا."
                )
            quality_values = [e.quality for e in available if e.quality is not None]
            quality = round(sum(quality_values) / len(quality_values), 2) if quality_values else None
            categories = {name: [e for e in evidence if e.category == name] for name in CATEGORIES}
            scores = [
                EducationalScore(
                    key="completeness",
                    label_ar="اكتمال البيانات",
                    value=completeness,
                    readiness="ready",
                    explanation_ar="نسبة الأدلة المتاحة، دون منح المفقود أي نقاط.",
                    breakdown=[{"available": len(available), "total": len(evidence)}],
                    independent_groups=len({e.evidence_group_id for e in valid}),
                    coverage=completeness,
                    quality=quality,
                ),
                self._score("quality", "جودة المصادر", evidence, "quality"),
                self._score("activity", "قوة النشاط", categories["activity"]),
                self._score("flow", "قوة التدفق", categories["flow"]),
                self._score("derivatives", "شدة حالة المشتقات", categories["derivatives"]),
                self._score("liquidity", "حالة السيولة والتنفيذ", categories["liquidity"]),
                self._score("spot_futures", "شدة فارق السعر", categories["spot_futures"]),
                self._score("conflict", "درجة التعارض", evidence, "conflict"),
                self._score("structural_risk", "المخاطر البنيوية", categories["risks"]),
            ]
            canonical = [
                {
                    "id": e.evidence_id,
                    "raw": e.raw_value,
                    "availability": e.availability,
                    "readiness": e.readiness,
                    "source_event_time": e.source_event_time,
                    "window_start": (
                        e.group_context.window_start if e.group_context else None
                    ),
                    "window_end": (
                        e.group_context.window_end if e.group_context else None
                    ),
                    "last_trade_time": (
                        e.group_context.last_trade_time if e.group_context else None
                    ),
                    "freshness_status": e.freshness_status,
                    "delta_baseline_ready": e.baseline_ready,
                    "delta_significant": e.delta_significant,
                    "price_move_significant": e.price_move_significant,
                    "calculation_version": CALCULATION_VERSION,
                }
                for e in evidence
            ]
            fingerprint = hashlib.sha256(
                json.dumps(canonical, sort_keys=True, default=str).encode()
            ).hexdigest()[:24]
            cache_key = (
                symbol.upper(),
                requested_market,
                fingerprint,
                CALCULATION_VERSION,
            )
            previous = self._cache.get(cache_key)
            if previous and not force_rebuild:
                cache_created = previous.cache_created_at or previous.generated_at
                cache_age = (datetime.now(UTC) - cache_created).total_seconds()
                if cache_age <= previous.cache_ttl_seconds:
                    self.reports_deduplicated += 1
                    return previous.model_copy(update={"report_source": "cache"})

            supporting = [e for e in valid if e.relation_to_observed_move == EvidenceRelation.CONFIRMS]
            contradicting = [
                e for e in valid if e.relation_to_observed_move == EvidenceRelation.CONTRADICTS
            ]
            neutral = [
                e
                for e in available
                if e.relation_to_observed_move
                in {
                    EvidenceRelation.NEUTRAL,
                    EvidenceRelation.NOT_APPLICABLE,
                    EvidenceRelation.INSUFFICIENT,
                }
            ]
            move = next((e for e in evidence if e.metric_name == "price_change_pct"), None)
            summary, risks, data_limitations, monitors, invalidations = self._dynamic_text(evidence)
            status = (
                "أدلة متاحة لكنها متعارضة"
                if supporting and contradicting
                else "البيانات ما زالت تجمع العينات"
                if completeness < 60
                else "قراءة تعليمية غير حاسمة"
            )
            sections = {
                name: {
                    "readiness": (
                        "ready"
                        if rows and all(e.valid_for_reading for e in rows)
                        else "partial"
                        if any(e.valid_for_reading for e in rows)
                        else "warming_up"
                        if any(e.availability == EvidenceAvailability.WARMING_UP for e in rows)
                        else "unavailable"
                    ),
                    "evidence_ids": [e.evidence_id for e in rows],
                }
                for name, rows in categories.items()
            }
            # Spread is a valid partial execution observation; depth/slippage remain explicit gaps.
            spread_rows = [e for e in evidence if e.metric_name == "spread_bps"]
            if spread_rows:
                available_spreads = [
                    item
                    for item in spread_rows
                    if item.valid_for_reading
                ]
                sections["execution"] = {
                    "readiness": "partial"
                    if available_spreads
                    else "unavailable",
                    "evidence_ids": [e.evidence_id for e in spread_rows],
                    "available_ar": [
                        f"سبريد {MARKET_AR.get(item.market_type, item.market_type)}: "
                        f"{item.formatted_value}"
                        for item in available_spreads
                    ],
                    "missing_ar": [
                        "Depth/Imbalance غير مكتملة",
                        "Slippage غير مكتمل",
                    ],
                    "summary_ar": (
                        "بيانات التنفيذ جزئية؛ السبريد متاح، لكن Depth وImbalance "
                        "وSlippage غير مكتملة. لا يمكن تقييم التنفيذ كاملًا من السبريد وحده."
                        if available_spreads
                        else "بيانات التنفيذ غير متاحة."
                    ),
                }
            large_engine = getattr(self.runtime, "large_trades", None)
            if large_engine is not None:
                diagnostics = large_engine.diagnostics()
                baseline_ready = bool(
                    diagnostics.get("baseline_ready")
                    or diagnostics.get("ready_symbols")
                    or diagnostics.get("events_processed")
                )
                event_count = diagnostics.get("events_detected", diagnostics.get("large_trades", 0))
                sections["large_trades"]["readiness"] = "ready" if baseline_ready else "warming_up"
                sections["large_trades"]["summary_ar"] = (
                    f"رُصدت {event_count} صفقة كبيرة في النافذة الحالية."
                    if baseline_ready and event_count
                    else "لم تُرصد صفقات كبيرة في النافذة الحالية."
                    if baseline_ready
                    else "المعيار الديناميكي للصفقات الكبيرة ما زال يجمع العينات."
                )

            report_time = datetime.now(UTC)
            snapshot_times = [
                item.group_context.snapshot_generated_at
                for item in evidence
                if item.group_context and item.group_context.snapshot_generated_at
            ]
            report = SymbolIntelligenceReport(
                report_id=uuid4().hex,
                symbol=symbol.upper(),
                requested_market=requested_market,
                generated_at=report_time,
                snapshot_generated_at=max(snapshot_times) if snapshot_times else report_time,
                cache_created_at=report_time,
                cache_ttl_seconds=1.0,
                calculation_version=CALCULATION_VERSION,
                report_source="generated",
                snapshot_fingerprint=fingerprint,
                overall_readiness=(
                    "ready"
                    if completeness >= 70 and quality is not None and quality >= 50
                    else "partial"
                    if available
                    else "unavailable"
                ),
                data_completeness=completeness,
                completeness_breakdown=completeness_breakdown,
                completeness_explanation_ar=completeness_explanation,
                data_quality=quality,
                executive_summary_ar=summary,
                data_limitations=data_limitations,
                market_status=status,
                observed_price_move={
                    "raw_value": move.raw_value if move else None,
                    "formatted_value": move.formatted_value if move else "غير متاح",
                },
                sections=sections,
                scores=scores,
                supporting_evidence=supporting,
                contradicting_evidence=contradicting,
                neutral_evidence=neutral,
                missing_evidence=missing,
                structural_risks=risks,
                questions_for_user=[
                    "هل الأدلة المتاحة مستقلة أم ناتجة عن المصدر نفسه؟",
                    "هل توقيت المصادر وجودتها كافيان لهذه القراءة؟",
                    "هل السيولة وتكلفة التنفيذ مقبولتان للدراسة؟",
                ],
                conditions_to_monitor=monitors,
                invalidation_of_current_reading=invalidations,
                glossary_items={
                    "Delta": "فرق حجم صفقات الشراء والبيع العدوانية في النافذة.",
                    "CVD": "المجموع التراكمي لتدفق الصفقات، وليس دليلًا مستقلًا عن مصدره.",
                    "Basis": "فارق السعر بين العقود والسوق الفوري.",
                    "OI": "إجمالي الفائدة المفتوحة في سوق العقود.",
                },
                limitations=[
                    "تقرير تعليمي مبني على بيانات السوق العامة، وليس توصية.",
                    "الارتباط لا يثبت السببية، والدرجات وصف لجودة الأدلة وليست توقعًا.",
                    "القرار والتقييم النهائيان مسؤولية المستخدم.",
                ],
                source_timestamps={e.evidence_id: e.source_event_time for e in evidence},
            )
            violations = self._invariant_violations(report)
            if violations:
                report.invariant_violations = violations
                report.overall_readiness = "partial"
                for score in report.scores:
                    if (
                        score.coverage == 0
                        or score.independent_groups == 0
                        and score.key not in {"completeness"}
                    ):
                        score.value = None
                        score.readiness = "unavailable"
                        score.not_computed_reason_ar = (
                            "أوقف الحساب لأن بوابة اتساق التقرير رصدت تناقضًا."
                        )
            self._cache[cache_key] = report
            self.reports_generated += 1
            self.last_report_time = report.generated_at
            return report
        except Exception:
            self.reports_failed += 1
            raise
        finally:
            self.total_latency += time.perf_counter() - started

    def diagnostics(self) -> dict[str, Any]:
        evidence = [
            item
            for report in self._cache.values()
            for item in (
                report.supporting_evidence
                + report.contradicting_evidence
                + report.neutral_evidence
                + report.missing_evidence
            )
        ]
        counts = Counter(item.availability.value for item in evidence)
        source_times = [item.source_event_time for item in evidence if item.source_event_time]
        skew = (
            (max(source_times) - min(source_times)).total_seconds()
            if len(source_times) > 1
            else 0.0
        )
        return {
            "reports_requested": self.reports_requested,
            "reports_generated": self.reports_generated,
            "reports_failed": self.reports_failed,
            "reports_deduplicated": self.reports_deduplicated,
            "average_generation_latency_ms": (
                self.total_latency / self.reports_requested * 1000
                if self.reports_requested
                else 0.0
            ),
            "evidence_available": counts["available"],
            "evidence_stale": counts["stale"],
            "evidence_missing": counts["unavailable"] + counts["warming_up"],
            "source_skew_seconds": skew,
            "storage_errors": self.runtime.database.errors,
            "last_report_time": self.last_report_time.isoformat() if self.last_report_time else None,
            "calculation_version": CALCULATION_VERSION,
            "cached_reports": len(self._cache),
        }
