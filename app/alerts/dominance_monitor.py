from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.content_engine.models import (
    EventType,
    EvidenceItem,
    MarketContentEvent,
)
from app.models.market import MarketEvent

logger = logging.getLogger(__name__)

# 429 retry/backoff constants for CoinGecko API
CG_MAX_429_RETRIES = 3
CG_BASE_429_BACKOFF = 1.0  # seconds
CG_MAX_429_BACKOFF = 30.0  # seconds

DOMINANCE_LEVELS = {
    "BTC.D": {"up": (58.50, 60.00), "down": (56.50, 55.00)},
    "USDT.D": {"up": (8.50, 9.00), "down": (8.00, 7.50)},
}
POLL_INTERVAL_SECONDS = 30
MAX_SAMPLE_GAP = timedelta(minutes=3)
COINGECKO_API = "https://api.coingecko.com/api/v3"
RISK_OFF = {
    "key": "risk_off",
    "label": "ضغط سيولة / تحوّط",
    "summary": (
        "انكماش القيمة السوقية أو صعود حصة USDT يرفعان الميل الدفاعي، "
        "ولا يحسمان اتجاه أصل بعينه."
    ),
    "scalping_filter": (
        "لا تُعامل الحالة وحدها كتفعيل لصفقة؛ اشترط اتساق حركة السعر والحجم."
    ),
}
RISK_ON = {
    "key": "risk_on",
    "label": "تحسّن شهية المخاطرة",
    "summary": (
        "تراجع حصة USDT وBTC مع نمو القيمة السوقية ينسجم مع توسع المشاركة، "
        "دون ضمان استمرارها."
    ),
    "scalping_filter": (
        "يلزم تأكيد الحركة بالسعر والحجم؛ غياب التأكيد يبقيها قراءة وصفية."
    ),
}
BTC_LED = {
    "key": "btc_led",
    "label": "قيادة نسبية للبيتكوين",
    "summary": (
        "ارتفاع حصة BTC مع سوق غير منكمش يشير إلى تركّز نسبي في البيتكوين، "
        "ولا يعمم على العملات البديلة."
    ),
    "scalping_filter": (
        "افصل قراءة البيتكوين عن العملات البديلة، وتحقق من تأكيد كل أصل."
    ),
}
MIXED = {
    "key": "mixed",
    "label": "سيولة مختلطة / انتظار تأكيد",
    "summary": "قراءات الهيمنة وحركة السوق غير متوافقة بما يكفي لتصنيف واضح.",
    "scalping_filter": (
        "اعتبر الحالة غير حاسمة وانتظر تأكيد حركة السعر والحجم."
    ),
}
RISK_FRAMEWORK_TEMPLATE = (
    "إطار مخاطر عام عند تطبيقه على صفقة: جني جزئي {partial:+g}%، "
    "جني كامل {full:+g}%، وحد خسارة {loss:+g}% من سعر التنفيذ المرجعي؛ "
    "لا يحدد اتجاه الصفقة."
)


def parse_dominance(
    global_payload: dict[str, Any], tether_payload: Any
) -> dict[str, float | None]:
    """Derive BTC and USDT market-cap shares from CoinGecko's public API."""
    data = global_payload["data"]
    total_market_cap = float(data["total_market_cap"]["usd"])
    if not isfinite(total_market_cap) or total_market_cap <= 0:
        raise ValueError("invalid_total_market_cap")
    btc_dominance = float(data["market_cap_percentage"]["btc"])
    if not isinstance(tether_payload, list) or not tether_payload:
        raise ValueError("tether_market_data_missing")
    tether_market_cap = float(tether_payload[0]["market_cap"])
    values = {
        "BTC.D": btc_dominance,
        "USDT.D": tether_market_cap / total_market_cap * 100,
        "market_cap_change_24h_pct": (
            float(change)
            if (change := data.get("market_cap_change_percentage_24h_usd")) is not None
            else None
        ),
    }
    if any(
        not isfinite(value) or value < 0 or value > 100
        for key, value in values.items()
        if key in DOMINANCE_LEVELS
    ):
        raise ValueError("invalid_dominance_values")
    market_change = values["market_cap_change_24h_pct"]
    if market_change is not None and not isfinite(market_change):
        raise ValueError("invalid_market_cap_change")
    return values


def crossed_levels(
    metric: str,
    previous: float,
    current: float,
    thresholds: dict[str, dict[str, tuple[float, float]]] | None = None,
) -> list[tuple[str, float]]:
    levels = (thresholds or DOMINANCE_LEVELS)[metric]
    crossed = []
    for level in levels["up"]:
        if previous < level <= current:
            crossed.append(("up", level))
    for level in levels["down"]:
        if previous > level >= current:
            crossed.append(("down", level))
    return crossed


def _setting(settings: Any, name: str, default: Any) -> Any:
    return getattr(settings, name, default)


def classify_market_regime(
    values: dict[str, float | None],
    baseline_btc: float = 57.68,
    baseline_usdt: float = 8.32,
    share_move_threshold: float = 0.15,
    market_move_threshold: float = 1.0,
) -> dict[str, str]:
    btc = values.get("BTC.D")
    usdt = values.get("USDT.D")
    market_move = values.get("market_cap_change_24h_pct")
    if btc is None or usdt is None or market_move is None:
        return MIXED.copy()

    btc_delta = btc - baseline_btc
    usdt_delta = usdt - baseline_usdt
    if market_move <= -market_move_threshold or (
        usdt_delta >= share_move_threshold and market_move < 0
    ):
        return RISK_OFF.copy()
    if (
        market_move >= market_move_threshold
        and usdt_delta <= -share_move_threshold
        and btc_delta <= -share_move_threshold
    ):
        return RISK_ON.copy()
    if (
        btc_delta >= share_move_threshold
        and market_move >= 0
        and usdt_delta < share_move_threshold
    ):
        return BTC_LED.copy()
    return MIXED.copy()


class DominanceMonitor:
    def __init__(self, runtime, settings=None) -> None:
        self.runtime = runtime
        self.levels = {
            "BTC.D": {
                "up": (
                    _setting(settings, "btc_dominance_up_level_1", 58.50),
                    _setting(settings, "btc_dominance_up_level_2", 60.00),
                ),
                "down": (
                    _setting(settings, "btc_dominance_down_level_1", 56.50),
                    _setting(settings, "btc_dominance_down_level_2", 55.00),
                ),
            },
            "USDT.D": {
                "up": (
                    _setting(settings, "usdt_dominance_up_level_1", 8.50),
                    _setting(settings, "usdt_dominance_up_level_2", 9.00),
                ),
                "down": (
                    _setting(settings, "usdt_dominance_down_level_1", 8.00),
                    _setting(settings, "usdt_dominance_down_level_2", 7.50),
                ),
            },
        }
        self.poll_interval_seconds = _setting(
            settings, "dominance_poll_interval_seconds", POLL_INTERVAL_SECONDS
        )
        self.baseline_btc = _setting(settings, "dominance_baseline_btc_pct", 57.68)
        self.baseline_usdt = _setting(settings, "dominance_baseline_usdt_pct", 8.32)
        self.share_move_threshold = _setting(
            settings,
            "dominance_share_move_threshold_pct", 0.15
        )
        self.market_move_threshold = _setting(
            settings,
            "dominance_market_move_threshold_pct", 1.0
        )
        self.risk_framework = {
            "partial_profit_pct": _setting(
                settings, "dominance_scalp_partial_profit_pct", 2.5
            ),
            "full_profit_pct": _setting(
                settings, "dominance_scalp_full_profit_pct", 5.0
            ),
            "loss_limit_pct": -_setting(
                settings, "dominance_scalp_loss_limit_pct", 2.0
            ),
        }
        self.risk_framework_note = RISK_FRAMEWORK_TEMPLATE.format(
            partial=self.risk_framework["partial_profit_pct"],
            full=self.risk_framework["full_profit_pct"],
            loss=self.risk_framework["loss_limit_pct"],
        )
        self.client = httpx.AsyncClient(
            timeout=10,
            headers={"User-Agent": "BinanceMarketIntelligence/0.1"},
        )
        self.previous: dict[str, float] = {}
        self.last_sample_at: datetime | None = None
        self.current_regime = MIXED.copy()
        self.metrics = {
            "samples": 0,
            "crossings": 0,
            "last_sample_at": None,
            "last_error": None,
        }

    async def close(self) -> None:
        await self.client.aclose()

    def diagnostics(self) -> dict[str, Any]:
        return {
            **self.metrics,
            "values": dict(self.previous),
            "levels": self.levels,
            "baseline": {"BTC.D": self.baseline_btc, "USDT.D": self.baseline_usdt},
            "regime": self.current_regime,
            "risk_framework": self.risk_framework,
            "poll_interval_seconds": self.poll_interval_seconds,
            "source": "coingecko",
        }

    async def fetch(self) -> dict[str, float | None]:
        last_429_err: Exception | None = None
        for attempt in range(CG_MAX_429_RETRIES + 1):
            try:
                global_response, tether_response = await asyncio.gather(
                    self.client.get(f"{COINGECKO_API}/global"),
                    self.client.get(
                        f"{COINGECKO_API}/coins/markets",
                        params={"vs_currency": "usd", "ids": "tether"},
                    ),
                )
                if global_response.status_code == 429 or tether_response.status_code == 429:
                    if attempt < CG_MAX_429_RETRIES:
                        # Check both responses for Retry-After header
                        retry_after = (
                            global_response.headers.get("Retry-After")
                            or tether_response.headers.get("Retry-After")
                        )
                        if retry_after and retry_after.isdigit():
                            wait = min(float(retry_after), CG_MAX_429_BACKOFF)
                        else:
                            wait = min(CG_BASE_429_BACKOFF * (2 ** attempt), CG_MAX_429_BACKOFF)
                        logger.warning(
                            "coingecko_429_retry attempt=%d wait=%.1fs",
                            attempt + 1,
                            wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                global_response.raise_for_status()
                tether_response.raise_for_status()
                return parse_dominance(global_response.json(), tether_response.json())
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    last_429_err = e
                    if attempt < CG_MAX_429_RETRIES:
                        retry_after = e.response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            wait = min(float(retry_after), CG_MAX_429_BACKOFF)
                        else:
                            wait = min(CG_BASE_429_BACKOFF * (2 ** attempt), CG_MAX_429_BACKOFF)
                        logger.warning(
                            "coingecko_429_retry attempt=%d wait=%.1fs",
                            attempt + 1,
                            wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                raise
        raise RuntimeError(f"coingecko_429_exhausted: {last_429_err}")

    async def run(self) -> None:
        while self.runtime.running:
            try:
                await self.observe(await self.fetch())
                self.metrics["last_error"] = None
            except (
                httpx.HTTPError,
                SQLAlchemyError,
                ValueError,
                KeyError,
                TypeError,
            ) as exc:
                self.previous.clear()
                self.last_sample_at = None
                self.metrics["last_error"] = type(exc).__name__
                logger.warning(
                    "dominance_monitor_sample_failed",
                    extra={"error_type": type(exc).__name__},
                    exc_info=True,
                )
            await asyncio.sleep(self.poll_interval_seconds)

    async def observe(
        self, values: dict[str, float | None], now: datetime | None = None
    ) -> list[tuple[str, str, float, float, float]]:
        sampled_at = now or datetime.now(UTC)
        if self.last_sample_at and sampled_at - self.last_sample_at > MAX_SAMPLE_GAP:
            self.previous.clear()

        for metric in self.levels:
            value = values.get(metric)
            if value is None or not isfinite(value) or not 0 <= value <= 100:
                raise ValueError(f"invalid_{metric}_value")
        self.current_regime = classify_market_regime(
            values,
            baseline_btc=self.baseline_btc,
            baseline_usdt=self.baseline_usdt,
            share_move_threshold=self.share_move_threshold,
            market_move_threshold=self.market_move_threshold,
        )
        crossed = []
        if self.previous:
            for metric in self.levels:
                current = values[metric]
                previous = self.previous.get(metric)
                if previous is None:
                    continue
                for direction, level in crossed_levels(
                    metric, previous, current, self.levels
                ):
                    crossed.append((metric, direction, level, previous, current))
                    await self._publish_crossing(
                        metric,
                        direction,
                        level,
                        previous,
                        current,
                        sampled_at,
                        values.get("market_cap_change_24h_pct"),
                        values,
                    )

        self.previous = {key: value for key, value in values.items() if value is not None}
        self.last_sample_at = sampled_at
        self.metrics["samples"] += 1
        self.metrics["last_sample_at"] = sampled_at.isoformat()
        self.metrics["crossings"] += len(crossed)
        return crossed

    async def _publish_crossing(
        self,
        metric: str,
        direction: str,
        level: float,
        previous: float,
        current: float,
        observed_at: datetime,
        market_cap_change: float | None,
        market_snapshot: dict[str, float | None],
    ) -> None:
        verb = "صعودًا" if direction == "up" else "هبوطًا"
        alert = MarketEvent(
            market_type="spot",
            symbol=metric,
            event_time=observed_at,
            source="coingecko_global",
            event_type=f"dominance_cross_{direction}_{level:.2f}",
            severity="warning",
            confidence=85,
            title=f"تم تجاوز مستوى {metric} عند {level:.2f}% {verb}",
            evidence={
                "previous_percent": round(previous, 4),
                "current_percent": round(current, 4),
                "crossed_level_percent": level,
                "source": "CoinGecko public global market data",
                "market_cap_change_24h_pct": market_cap_change,
                "BTC.D": market_snapshot.get("BTC.D"),
                "USDT.D": market_snapshot.get("USDT.D"),
                "حالة السيولة": self.current_regime["label"],
                "دلالة السوق": self.current_regime["summary"],
                "فلتر المضاربة": self.current_regime["scalping_filter"],
                "إطار المخاطر العام": self.risk_framework_note,
            },
        )
        event = self._content_event(
            metric,
            direction,
            level,
            previous,
            current,
            observed_at,
            market_cap_change,
            market_snapshot,
        )
        fingerprint = hashlib.sha256(
            f"{metric}:{direction}:{level:.2f}".encode()
        ).hexdigest()
        await self.runtime.content_events.repository.save(event, fingerprint)
        await self.runtime.alerts.publish(alert, data_fresh=True)

    def _content_event(
        self,
        metric: str,
        direction: str,
        level: float,
        previous: float,
        current: float,
        observed_at: datetime,
        market_cap_change: float | None = None,
        market_snapshot: dict[str, float | None] | None = None,
    ) -> MarketContentEvent:
        identity = (
            f"{metric}:{direction}:{level:.2f}:"
            f"{int(observed_at.timestamp())}"
        )
        event_id = hashlib.sha256(identity.encode()).hexdigest()[:32]
        market_direction = (
            "bearish" if (metric == "BTC.D" and direction == "up")
            or (metric == "USDT.D" and direction == "up")
            else "bullish"
        )
        explanations = {
            "dominance": f"قراءة {metric} من بيانات CoinGecko العامة.",
            "crossed_level": f"المستوى المحدد لعبور {metric}.",
            "previous_dominance": "آخر قراءة سليمة قبل العبور.",
        }
        facts = [
            ("dominance", current, market_direction),
            ("crossed_level", level, market_direction),
            ("previous_dominance", previous, market_direction),
        ]
        market_change = market_cap_change
        if market_change is not None:
            facts.append(
                (
                    "global_market_cap_change_24h",
                    market_change,
                    "bearish" if market_change < 0 else "bullish",
                )
            )
        explanations["global_market_cap_change_24h"] = (
            "تغير القيمة السوقية الإجمالية خلال 24 ساعة من CoinGecko."
        )
        evidence = [
            EvidenceItem(
                evidence_id=hashlib.sha256(
                    f"{event_id}:{fact_type}".encode()
                ).hexdigest()[:32],
                event_id=event_id,
                evidence_type=fact_type,
                source_module="coingecko",
                source_group="coingecko_global",
                source_market="global",
                symbol=metric,
                observed_at=observed_at,
                source_event_time=observed_at,
                value=value,
                unit="%",
                direction=fact_direction,
                contribution_score=85,
                reliability_score=85,
                freshness_seconds=0,
                freshness_status="fresh",
                readiness_status="ready",
                relation="supports",
                explanation_ar=explanations[fact_type],
                raw_reference={
                    "kind": "dominance_threshold_crossing",
                    "field": fact_type,
                    "window": "30s",
                },
                calculation_version="dominance-1.0",
            )
            for fact_type, value, fact_direction in facts
        ]
        verb = "صعودًا" if direction == "up" else "هبوطًا"
        regime = self.current_regime
        return MarketContentEvent(
            event_id=event_id,
            symbol=metric,
            market="global",
            event_type=EventType.DOMINANCE_LEVEL_BREAK,
            detected_at=observed_at,
            event_time=observed_at,
            window_start=observed_at
            - timedelta(seconds=self.poll_interval_seconds),
            window_end=observed_at,
            direction=market_direction,
            title_hint=f"كسر {metric} مستوى {level:.2f}% {verb}",
            summary_hint=(
                f"عبرت هيمنة {metric} مستوى {level:.2f}% {verb}. "
                "قراءة وصفية لا تحسم اتجاه السوق بمفردها."
            ),
            event_score=85,
            confidence_score=80.5,
            data_completeness=100,
            freshness_status="fresh",
            evidence_count=len(evidence),
            supporting_evidence_count=len(evidence),
            conflicting_evidence_count=0,
            readiness_status="ready",
            severity="high",
            novelty_score=100,
            status="accepted",
            calculation_version="dominance-1.0",
            metadata={
                "provider": "CoinGecko",
                "crossing_direction": direction,
                "crossed_level_percent": level,
                "previous_percent": previous,
                "current_percent": current,
                "market_cap_change_24h_pct": market_change,
                "current_dominance": {
                    "BTC.D": (market_snapshot or {}).get("BTC.D"),
                    "USDT.D": (market_snapshot or {}).get("USDT.D"),
                },
                "market_regime": regime["key"],
                "market_regime_label": regime["label"],
                "market_regime_summary": regime["summary"],
                "scalping_filter": regime["scalping_filter"],
                "risk_framework": self.risk_framework,
                "risk_framework_note": self.risk_framework_note,
            },
            evidence=evidence,
        )
