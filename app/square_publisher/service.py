from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy import exists, func, literal_column, select
from sqlalchemy.exc import SQLAlchemyError

from app.content_engine.models import (
    DEFAULT_SQUARE_EXCLUDED_STABLECOINS,
    MANUAL_REVIEW_ONLY_EVENT_TYPES,
    SQUARE_GROWTH_EVENT_TYPES,
    is_excluded_square_stablecoin,
    qualifies_square_growth_event,
)
from app.content_engine.writer.trade_scenarios import (
    coin_tag,
    is_valid_trade_scenario,
)
from app.image_studio import IMAGE_TYPES
from app.storage.database import (
    ContentDraftFactRecord,
    ContentDraftRecord,
    ContentEventRecord,
    ContentPublishAnalyticsRecord,
    ContentPublishAttemptRecord,
    ContentPublishRecord,
    ContentReviewRecord,
)

STATUSES = {
    "pending_publish",
    "publishing",
    "published",
    "publish_failed",
    "retry_scheduled",
    "cancelled",
}
AUTH_CODES = {"220003", "220004"}
MAX_NETWORK_ATTEMPTS = 3
DAILY_POST_LIMIT = 30
GLOBAL_COOLDOWN_MINUTES = 180
SYMBOL_COOLDOWN_MINUTES = 360
PUBLISH_INTERVAL_SECONDS = GLOBAL_COOLDOWN_MINUTES * 60
DAILY_LIMIT_ERROR = "platform_error_220009"
PLATFORM_RESTRICTION_ERROR = "platform_error_30023"
# Binance's moderation notice applies a three-day publishing restriction.
# Stay quiet for the full window so an early probe cannot extend the sanction.
PLATFORM_RESTRICTION_COOLDOWN = timedelta(hours=72)
ACTIONABILITY_BY_EVENT = {
    # A ranking-only trend reading is useful as continuity content, but it must
    # not outrank evidence-rich order-flow, whale, liquidation or derivatives
    # events merely because the coin is currently popular.
    "TREND_MARKET_READING": 72,
    "CHART_TECHNICAL_ANALYSIS": 76,
    "MULTI_EVIDENCE_MARKET_EVENT": 100,
    "DOMINANCE_LEVEL_BREAK": 84,
    "LIQUIDATION_BURST": 98,
    "FAILED_BREAKOUT": 96,
    "BREAKOUT_ATTEMPT": 94,
    "CVD_PRICE_DIVERGENCE": 92,
    "OPEN_INTEREST_FLUSH": 90,
    "OPEN_INTEREST_EXPANSION": 88,
    "LIQUIDITY_VACUUM": 86,
    "ORDER_BOOK_WALL": 84,
    "LARGE_TRADE_CLUSTER": 82,
    "VOLUME_EXPANSION": 80,
    "SPOT_FUTURES_DIVERGENCE": 78,
    "LEAD_LAG_SHIFT": 72,
    "BASIS_ANOMALY": 66,
    "FUNDING_EXTREME": 60,
}
DEEP_INTELLIGENCE_FACTS = {
    "large_trade_count", "large_trade_notional", "buy_notional", "sell_notional",
    "liquidations", "liquidation_count", "open_interest", "open_interest_change",
    "funding", "basis", "delta", "cvd", "orderbook_imbalance", "depth_imbalance",
    "wall_strength", "vacuum_score",
}
RAW_MARKET_FACTS = {
    "price", "price_change_24h", "quote_volume_24h", "volume", "spread",
}
CONTENT_CATEGORY_BY_EVENT = {
    "TREND_MARKET_READING": "coin_report",
    "CHART_TECHNICAL_ANALYSIS": "coin_report",
    "ORDER_BOOK_WALL": "order_flow",
    "LIQUIDITY_VACUUM": "order_flow",
    "LARGE_TRADE_CLUSTER": "whales",
    "CVD_PRICE_DIVERGENCE": "whales",
    "LIQUIDATION_BURST": "liquidations",
    "OPEN_INTEREST_FLUSH": "liquidations",
    "BREAKOUT_ATTEMPT": "trade_setup",
    "FAILED_BREAKOUT": "trade_setup",
    "VOLUME_EXPANSION": "trade_setup",
    "MULTI_EVIDENCE_MARKET_EVENT": "coin_report",
    "OPEN_INTEREST_EXPANSION": "derivatives",
    "FUNDING_EXTREME": "derivatives",
    "SPOT_FUTURES_DIVERGENCE": "cross_market",
    "BASIS_ANOMALY": "cross_market",
    "LEAD_LAG_SHIFT": "cross_market",
    "DOMINANCE_LEVEL_BREAK": "cross_market",
}
MAJOR_SYMBOL_PRIORITY = {
    "BTCUSDT": 98,
    "ETHUSDT": 96,
    "BNBUSDT": 92,
    "SOLUSDT": 90,
    "XRPUSDT": 88,
    "DOGEUSDT": 84,
    "ADAUSDT": 82,
}


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="strict")).hexdigest()


def _normalized_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


class SquarePublisherService:
    def __init__(
        self,
        runtime,
        enabled=False,
        credential_file="",
        max_age=3600,
        global_cooldown_minutes=GLOBAL_COOLDOWN_MINUTES,
        symbol_cooldown_minutes=SYMBOL_COOLDOWN_MINUTES,
        daily_post_limit=30,
        excluded_stablecoins=DEFAULT_SQUARE_EXCLUDED_STABLECOINS,
        image_posts_enabled=False,
    ):
        if global_cooldown_minutes < 1:
            raise ValueError("global_cooldown_must_be_positive")
        if daily_post_limit < 1:
            raise ValueError("daily_post_limit_must_be_positive")
        self.runtime = runtime
        self.enabled = enabled
        self.credential_file = credential_file
        self.max_age = max(int(max_age or 0), 3600)
        self.global_cooldown_minutes = global_cooldown_minutes
        self.symbol_cooldown_minutes = symbol_cooldown_minutes
        self.daily_post_limit = daily_post_limit
        self.image_posts_enabled = bool(image_posts_enabled)
        self.excluded_stablecoins = frozenset(
            str(asset).strip().upper()
            for asset in excluded_stablecoins
            if str(asset).strip()
        )
        self.max_network_attempts = MAX_NETWORK_ATTEMPTS
        self.retry_backoff_seconds = 2
        self.retry_network_errors = True
        self.duplicate_detection_enabled = True
        self.duplicate_text_normalization_enabled = True
        self.duplicate_event_fingerprint_enabled = True
        self._locks = {}
        self._network_retry_after: dict[str, float] = {}
        self._rate = asyncio.Semaphore(1)
        self._publish_times = deque()
        self._status_cache: dict = {}
        self._pacing_status_refreshed = False
        self.metrics = {
            "attempts": 0,
            "published": 0,
            "published_today": 0,
            "failed": 0,
            "last_error": None,
            "last_publish_at": None,
            "last_platform_post_id": None,
            "duplicate_draft_rejections": 0,
            "duplicate_event_rejections": 0,
            "duplicate_hash_rejections": 0,
            "materially_duplicated_rejections": 0,
            "stale_rejections": 0,
            "platform_rate_limit_errors": 0,
            "authentication_errors": 0,
            "network_errors": 0,
            "scheduler_state": "starting",
            "next_publish_at": None,
            "last_selected_symbol": None,
            "last_selected_event_type": None,
            "image_posts": 0,
            "image_missing_fallbacks": 0,
        }

    def _has_available_image_provider(self) -> bool:
        """Check if there's an available image provider (local or HTTP)."""
        studio = getattr(self.runtime, "image_studio", None)
        if studio is None:
            return False
        capabilities = studio.capabilities()
        return bool(capabilities.get("available"))

    async def run(self):
        """Continuously drain approved drafts; eligibility, not volume, controls publishing."""
        await self._recover_queue_after_restart()
        while self.runtime.running:
            if not self.enabled:
                await asyncio.sleep(2)
                continue
            try:
                async with self.runtime.database.sessions() as session:
                    gate = await self._publishing_gate(session)
                    self._record_pacing_gate(gate)
                    if gate["reason"]:
                        await asyncio.sleep(2)
                        continue
                    drafts = (
                        await session.scalars(
                            self._candidate_query()
                            .order_by(
                                ContentEventRecord.event_score.desc(),
                                ContentDraftRecord.generated_at.desc(),
                            )
                            .limit(50)
                        )
                    ).all()
                    ai_drafts = [d for d in drafts if getattr(d, "editorial_provider", None) == "pro_analyst_ai" or "pro_analyst_ai" in (getattr(d, "payload", "") or "")]
                    if ai_drafts:
                        drafts = ai_drafts
                    recent_types = (
                        await session.scalars(
                            select(ContentEventRecord.event_type)
                            .join(
                                ContentPublishRecord,
                                ContentPublishRecord.event_id == ContentEventRecord.event_id,
                            )
                            .where(ContentPublishRecord.status == "published")
                            .order_by(ContentPublishRecord.published_at.desc())
                            .limit(12)
                        )
                    ).all()
                drafts = [
                    draft for draft in drafts
                    if self._qualifies_draft(draft)
                    and not self._is_excluded_stablecoin(draft.symbol)
                ]
                now = datetime.now(UTC)
                eligible_drafts = []
                cooldown_expiries = []
                async with self.runtime.database.sessions() as session:
                    for draft in drafts:
                        expiry = await self._symbol_cooldown_expiry(
                            session, draft.symbol, now
                        )
                        if expiry and now < expiry:
                            cooldown_expiries.append(expiry)
                            continue
                        eligible_drafts.append(draft)
                drafts = eligible_drafts
                if not drafts and cooldown_expiries:
                    self.metrics["scheduler_state"] = "symbol_cooldown"
                    self.metrics["next_publish_at"] = min(
                        cooldown_expiries
                    ).isoformat()
                    await asyncio.sleep(2)
                    continue
                recent_category_counts = {}
                for event_type in recent_types:
                    category = self._content_category(event_type)
                    recent_category_counts[category] = recent_category_counts.get(category, 0) + 1
                drafts.sort(
                    key=lambda draft: (
                        self._professional_priority(
                            draft,
                            self._symbol_focus(draft.symbol),
                            self._trend_rank(draft.symbol),
                            recent_category_counts.get(
                                self._content_category_from_draft(draft), 0
                            ),
                        ),
                    ),
                    reverse=True,
                )
                if drafts:
                    draft = drafts[0]
                    async with self.runtime.database.sessions() as session:
                        existing = await session.scalar(
                            select(ContentPublishRecord).where(
                                ContentPublishRecord.draft_id == draft.draft_id
                            )
                        )
                    if not existing or existing.status in {
                        "pending_publish",
                        "retry_scheduled",
                    }:
                        publish_id = await self.queue(draft.draft_id)
                        if time.monotonic() >= self._network_retry_after.get(
                            publish_id, 0
                        ):
                            data = json.loads(draft.payload)
                            self.metrics["last_selected_symbol"] = draft.symbol
                            self.metrics["last_selected_event_type"] = data.get(
                                "event_type"
                            )
                            await self.publish(publish_id)
            except asyncio.CancelledError:
                raise
            except (OSError, RuntimeError, SQLAlchemyError, ValueError):
                self.metrics["failed"] += 1
                self.metrics["last_error"] = "publisher_loop_error"
            await asyncio.sleep(2)

    async def _recover_queue_after_restart(self, now=None):
        """Resolve records left in transient states by a process restart."""
        now = now or datetime.now(UTC)
        cutoff = now - timedelta(seconds=self.max_age)
        transient = {"pending_publish", "publishing", "retry_scheduled"}
        async with (
            self.runtime.database._write_lock,
            self.runtime.database.sessions() as session,
        ):
            rows = (
                await session.scalars(
                    select(ContentPublishRecord).where(
                        ContentPublishRecord.status.in_(transient)
                    )
                )
            ).all()
            if not rows:
                return
            draft_ids = [row.draft_id for row in rows]
            drafts = {
                draft.draft_id: draft
                for draft in (
                    await session.scalars(
                        select(ContentDraftRecord).where(
                            ContentDraftRecord.draft_id.in_(draft_ids)
                        )
                    )
                ).all()
            }
            for row in rows:
                draft = drafts.get(row.draft_id)
                if not draft or self._aware(draft.generated_at) < cutoff:
                    row.status = "cancelled"
                    row.safe_error = "stale_draft"
                elif row.status == "publishing":
                    row.status = "retry_scheduled"
                    row.safe_error = "recovered_after_restart"
            await session.commit()

    @staticmethod
    def _aware(value):
        if value is None or value.tzinfo is not None:
            return value
        return value.replace(tzinfo=UTC)

    def _symbol_focus(self, symbol):
        """Blend major-coin importance with the live cross-market ranking."""
        score = MAJOR_SYMBOL_PRIORITY.get(str(symbol).upper(), 0)
        rankings = getattr(self.runtime, "rankings", {}) or {}
        for rows in rankings.values():
            for row in rows[:25]:
                if str(row.get("symbol", "")).upper() == str(symbol).upper():
                    rank = max(1, int(row.get("rank") or 25))
                    score = max(score, 102 - rank * 2)
                    break
        return score

    def _trend_rank(self, symbol):
        """Return live rank separately from static major-coin importance."""
        target = str(symbol).upper()
        ranks = []
        rankings = getattr(self.runtime, "rankings", {}) or {}
        for rows in rankings.values():
            for position, row in enumerate(rows[:30], 1):
                if str(row.get("symbol", "")).upper() != target:
                    continue
                try:
                    ranks.append(max(1, int(row.get("rank") or position)))
                except (TypeError, ValueError):
                    ranks.append(position)
                break
        return min(ranks) if ranks else None

    @staticmethod
    def _trend_bonus(trend_rank):
        if trend_rank is None or trend_rank > 20:
            return 0
        return 42 - (max(1, trend_rank) - 1) * 1.5

    @staticmethod
    def _professional_priority(
        draft, symbol_focus=0, trend_rank=None, category_count=0
    ):
        """Prefer evidence-rich, polished and readable analytical drafts."""
        data = json.loads(draft.payload)
        style = str(data.get("selected_style") or draft.selected_style).upper()
        source_context = (
            data.get("opening_source_context")
            or data.get("closing_source_context")
            or {}
        )
        evidence_types = set(source_context.get("selected_evidence") or [])
        deep_fact_count = len(evidence_types & DEEP_INTELLIGENCE_FACTS)
        raw_only = bool(evidence_types) and evidence_types <= RAW_MARKET_FACTS
        actionability = ACTIONABILITY_BY_EVENT.get(
            str(data.get("event_type") or ""), 50
        )
        signal = (data.get("metadata") or {}).get("growth_signal") or {}
        source_quality = (
            float(signal.get("event_score") or 0) * 0.45
            + float(signal.get("confidence_score") or 0) * 0.30
            + float(signal.get("data_completeness") or 0) * 0.25
        )
        signal_zscore = abs(
            float(
                signal.get("volume_zscore")
                or signal.get("wall_strength_zscore")
                or 0
            )
        )
        intelligence_score = min(deep_fact_count, 4) * 12
        if raw_only:
            intelligence_score -= 8
        # Live trend is valuable only when supported by decision-grade facts.
        # This lets evidence-rich trending coins compete with other strong
        # events while keeping raw price/volume trend summaries near the back.
        decision_score = (
            actionability
            + intelligence_score
            + source_quality * 0.5
            + min(signal_zscore, 10) * 2
            + min(float(symbol_focus or 0), 100) * 0.45
            + SquarePublisherService._trend_bonus(trend_rank)
            + max(0, 3 - category_count) * 2
        )
        return (
            int(data.get("event_type") == "AI_TRADE_SCENARIO"),
            decision_score,
            deep_fact_count,
            -int(trend_rank or 999),
            symbol_focus,
            float(data.get("quality_score") or 0),
            float(data.get("readability_score") or 0),
            int(style == "PROFESSIONAL_ANALYTICAL"),
            float(data.get("engagement_score") or 0),
            -float(data.get("similarity_score") or 1),
            SquarePublisherService._aware(draft.generated_at).timestamp(),
        )

    @staticmethod
    def _content_category(event_type):
        return CONTENT_CATEGORY_BY_EVENT.get(str(event_type or ""), "market_update")

    @classmethod
    def _content_category_from_draft(cls, draft):
        data = json.loads(draft.payload)
        return cls._content_category(data.get("event_type"))

    @staticmethod
    def _qualifies_draft(draft):
        data = json.loads(draft.payload)
        if data.get("editorial_provider") == "editorial_local":
            return False
        if data.get("event_type") in ("CHART_TECHNICAL_ANALYSIS", "AI_TRADE_SCENARIO", "ONCHAIN_PULSE", "EDU_DAILY") or data.get("editorial_provider") in ("pro_analyst_ai", "education_engine"):
            return True
        metadata = (data.get("metadata") or {}).get("growth_signal") or {}
        return qualifies_square_growth_event(data.get("event_type"), metadata)

    def _is_excluded_stablecoin(self, symbol):
        return is_excluded_square_stablecoin(symbol, self.excluded_stablecoins)

    async def _symbol_cooldown_expiry(self, session, symbol, now):
        if not symbol or self.symbol_cooldown_minutes <= 0:
            return None
        published_at = await session.scalar(
            select(ContentPublishRecord.published_at)
            .join(
                ContentDraftRecord,
                ContentDraftRecord.draft_id == ContentPublishRecord.draft_id,
            )
            .where(
                ContentPublishRecord.status == "published",
                ContentDraftRecord.symbol == symbol,
            )
            .order_by(ContentPublishRecord.published_at.desc())
            .limit(1)
        )
        published_at = self._aware(published_at)
        if not published_at:
            return None
        expiry = published_at + timedelta(minutes=self.symbol_cooldown_minutes)
        return expiry if now < expiry else None

    async def _publishing_gate(self, session, now=None, symbol=None):
        now = now or datetime.now(UTC)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        published_today = await session.scalar(
            select(func.count()).select_from(ContentPublishRecord).where(
                ContentPublishRecord.status == "published",
                ~ContentPublishRecord.draft_id.like("rec-%"),
                ContentPublishRecord.published_at >= day_start,
                ContentPublishRecord.published_at < day_end,
            )
        ) or 0
        platform_limit_hit = await session.scalar(
            select(ContentPublishRecord.id).where(
                ContentPublishRecord.safe_error == DAILY_LIMIT_ERROR,
                ContentPublishRecord.created_at >= day_start,
                ContentPublishRecord.created_at < day_end,
            ).limit(1)
        )
        last_published = await session.scalar(
            select(ContentPublishRecord.published_at).where(
                ContentPublishRecord.status == "published"
            ).order_by(ContentPublishRecord.published_at.desc()).limit(1)
        )
        last_published = self._aware(last_published)
        restriction_query = select(func.min(ContentPublishRecord.created_at)).where(
            ContentPublishRecord.safe_error == PLATFORM_RESTRICTION_ERROR
        )
        if last_published:
            restriction_query = restriction_query.where(
                ContentPublishRecord.created_at > last_published
            )
        restriction_started_at = self._aware(
            await session.scalar(restriction_query)
        )
        restriction_ends_at = (
            restriction_started_at + PLATFORM_RESTRICTION_COOLDOWN
            if restriction_started_at
            else None
        )
        if restriction_ends_at and now < restriction_ends_at:
            return {
                "reason": "platform_restricted",
                "next_publish_at": restriction_ends_at,
                "published_today": published_today,
            }
        if published_today >= self.daily_post_limit or platform_limit_hit:
            return {
                "reason": "daily_limit_reached",
                "next_publish_at": day_end,
                "published_today": published_today,
            }
        global_cooldown = timedelta(minutes=self.global_cooldown_minutes)
        next_publish_at = (
            last_published + global_cooldown
            if last_published and global_cooldown.total_seconds() > 0
            else None
        )
        if next_publish_at and now < next_publish_at:
            return {
                "reason": "pacing",
                "next_publish_at": next_publish_at,
                "published_today": published_today,
            }
        symbol_expiry = await self._symbol_cooldown_expiry(
            session, symbol, now
        )
        if symbol_expiry:
            return {
                "reason": "symbol_cooldown",
                "next_publish_at": symbol_expiry,
                "published_today": published_today,
            }
        return {
            "reason": None,
            "next_publish_at": None,
            "published_today": published_today,
        }

    def _candidate_query(self, now=None):
        """Select fresh approved work without being starved by terminal history."""
        now = now or datetime.now(UTC)
        cutoff = now - timedelta(seconds=self.max_age)
        approved_review = exists(
            select(ContentReviewRecord.id).where(
                ContentReviewRecord.draft_id == ContentDraftRecord.draft_id,
                ContentReviewRecord.status == "approved",
            )
        )
        terminal_publish = exists(
            select(ContentPublishRecord.id).where(
                ContentPublishRecord.draft_id == ContentDraftRecord.draft_id,
                ContentPublishRecord.status.not_in(
                    {"pending_publish", "retry_scheduled"}
                ),
            )
        )
        return (
            select(ContentDraftRecord)
            .join(
                ContentEventRecord,
                ContentEventRecord.event_id == ContentDraftRecord.event_id,
            )
            .where(
                ContentDraftRecord.status == "approved_for_publishing",
                ContentDraftRecord.generated_at >= cutoff,
                ContentEventRecord.status.in_(("accepted", "expired")),
                ContentEventRecord.event_type.in_((*SQUARE_GROWTH_EVENT_TYPES, "AI_TRADE_SCENARIO", "ONCHAIN_PULSE", "EDU_DAILY")),
                ContentEventRecord.event_time >= cutoff,
                approved_review,
                ~terminal_publish,
            )
        )

    async def _draft_identity(self, session, draft, data):
        facts = (
            await session.scalars(
                select(ContentDraftFactRecord).where(
                    ContentDraftFactRecord.draft_id == draft.draft_id
                )
            )
        ).all()
        fact_values = []
        for row in facts:
            fact = json.loads(row.payload)
            raw = fact.get("raw_value")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                raw = format(float(raw), ".8g")
            fact_values.append(
                (fact.get("fact_type"), raw, fact.get("unit"), fact.get("verification_status"))
            )
        material = {
            "symbol": draft.symbol,
            "event_type": data.get("event_type"),
            "direction": data.get("direction"),
            "severity": data.get("severity"),
            "confirmation_state": data.get("confirmation_state")
            or data.get("closing_source_context", {}).get("confirmation_state"),
            "conflicts": data.get("conflicting_evidence_count", 0),
            "content_angle": data.get("content_angle"),
            "facts": sorted(fact_values, key=str),
        }
        final_text = data.get("final_rendered_text", "")
        return {
            "final_rendered_hash": data.get("final_rendered_hash", ""),
            "normalized_text_hash": _sha(_normalized_text(final_text)),
            "event_fingerprint": _sha(
                json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            ),
            "editorial_fingerprint": _sha(
                "|".join(
                    str(data.get(key, ""))
                    for key in ("opening_fingerprint", "closing_fingerprint", "content_angle")
                )
            ),
        }

    async def _eligibility_error(self, session, draft, data):
        if self._is_excluded_stablecoin(draft.symbol):
            return "stablecoin_excluded"
        now = datetime.now(UTC)
        generated_at = datetime.fromisoformat(data["generated_at"])
        if generated_at.tzinfo is None:
            generated_at = generated_at.replace(tzinfo=UTC)
        if (now - generated_at).total_seconds() > self.max_age:
            return "stale_draft"
        event = await session.scalar(
            select(ContentEventRecord).where(ContentEventRecord.event_id == draft.event_id)
        )
        if data.get("editorial_provider") == "editorial_local":
            return "editorial_local_blocked"
        if not event or event.status not in ("accepted", "expired"):
            return "stale_event"
        event_data = json.loads(event.payload)
        if event_data.get("event_type") not in ("AI_TRADE_SCENARIO", "ONCHAIN_PULSE", "EDU_DAILY") and not qualifies_square_growth_event(
            event_data.get("event_type"), event_data.get("metadata")
        ):
            return "signal_not_qualified"
        event_time = datetime.fromisoformat(event_data["event_time"])
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=UTC)
        if (now - event_time).total_seconds() > self.max_age:
            return "stale_event"
        if data.get("factual_score") != 100:
            return "fact_check_failed"
        if data.get("compliance_score") != 100:
            return "compliance_failed"
        facts = (
            await session.scalars(
                select(ContentDraftFactRecord).where(
                    ContentDraftFactRecord.draft_id == draft.draft_id
                )
            )
        ).all()
        if data.get("event_type") not in ("AI_TRADE_SCENARIO", "ONCHAIN_PULSE") and (not facts or any(
            json.loads(fact.payload).get("verification_status") != "verified"
            for fact in facts
        )):
            return "fact_check_failed"
        if not data.get("final_unicode_check"):
            return "invalid_unicode"
        text = data.get("final_rendered_text", "")
        try:
            valid_hash = bool(text) and _sha(text) == data.get("final_rendered_hash")
        except UnicodeError:
            valid_hash = False
        if not valid_hash:
            return "invalid_unicode"
        trade_scenario = data.get("trade_scenario")
        if trade_scenario:
            if (
                not is_valid_trade_scenario(
                    trade_scenario,
                    symbol=draft.symbol,
                    market=data.get("market"),
                    event_id=draft.event_id,
                )
                or self._aware(datetime.fromisoformat(trade_scenario["expires_at"])) < now
            ):
                return "trade_scenario_expired_or_invalid"
            if coin_tag(trade_scenario) not in text:
                return "coin_tag_missing"
        review = await session.scalar(
            select(ContentReviewRecord).where(
                ContentReviewRecord.draft_id == draft.draft_id,
                ContentReviewRecord.status == "approved",
            )
        )
        if draft.status != "approved_for_publishing" or not review:
            return "draft_not_approved"
        if event_data.get("event_type") in MANUAL_REVIEW_ONLY_EVENT_TYPES:
            review_data = json.loads(review.payload)
            reviewer_id = review_data.get("reviewer_user_id")
            auto_approved_square_signal = (
                event_data.get("event_type") in SQUARE_GROWTH_EVENT_TYPES
                and review_data.get("metadata", {}).get("reviewer_source")
                == "system_auto"
                and getattr(
                    getattr(self.runtime, "operations", None), "values", {}
                ).get("publishing_mode") == "AUTO"
                and getattr(
                    getattr(self.runtime, "operations", None), "values", {}
                ).get("auto_approval_enabled", False)
            )
            if (
                not auto_approved_square_signal
                and (
                    not isinstance(reviewer_id, int)
                    or reviewer_id <= 0
                    or review_data.get("metadata", {}).get("reviewer_source")
                    == "system_auto"
                )
            ):
                return "manual_review_required"
        return None

    async def _duplicate_error(self, session, draft, identity, current_publish_id=None):
        if not self.duplicate_detection_enabled:
            return None
        published = ContentPublishRecord.status == "published"
        current = (
            ContentPublishRecord.publish_id != current_publish_id
            if current_publish_id
            else True
        )
        if await session.scalar(
            select(ContentPublishRecord.publish_id)
            .where(published, current, ContentPublishRecord.draft_id == draft.draft_id)
            .limit(1)
        ):
            return "duplicate_draft"
        if await session.scalar(
            select(ContentPublishRecord.publish_id)
            .where(published, current, ContentPublishRecord.event_id == draft.event_id)
            .limit(1)
        ):
            return "duplicate_event"

        def has_published_value(payload_key, value):
            payload_value = func.json_extract(
                ContentPublishRecord.payload,
                literal_column(f"'$.{payload_key}'"),
            )
            return session.scalar(
                select(ContentPublishRecord.publish_id)
                .where(published, current, payload_value == value)
                .limit(1)
            )

        if await has_published_value(
            "final_rendered_hash", identity["final_rendered_hash"]
        ):
            return "duplicate_final_hash"
        if self.duplicate_text_normalization_enabled and await has_published_value(
            "normalized_text_hash", identity["normalized_text_hash"]
        ):
            return "duplicate_final_hash"
        if self.duplicate_event_fingerprint_enabled and await has_published_value(
            "event_fingerprint", identity["event_fingerprint"]
        ):
            return "duplicate_event_fingerprint"
        if self.duplicate_event_fingerprint_enabled and await has_published_value(
            "material_fingerprint", identity["event_fingerprint"]
        ):
            return "materially_duplicated"
        return None

    def _key(self):
        if not self.credential_file:
            return ""
        try:
            for line in Path(self.credential_file).read_text(encoding="utf-8-sig").splitlines():
                if line.strip().startswith("BINANCE_SQUARE_OPENAPI_KEY="):
                    return line.split("=", 1)[1].strip()
        except OSError:
            return ""
        return ""

    async def queue(self, draft_id):
        async with self.runtime.database._write_lock, self.runtime.database.sessions() as s:
            d = await s.scalar(
                select(ContentDraftRecord).where(ContentDraftRecord.draft_id == draft_id)
            )
            if not d or d.status != "approved_for_publishing":
                raise ValueError("draft_not_approved")
            old = await s.scalar(
                select(ContentPublishRecord).where(ContentPublishRecord.draft_id == draft_id)
            )
            if old:
                return old.publish_id
            pid = f"publish-{uuid4().hex}"
            now = datetime.now(UTC)
            draft_payload = json.loads(d.payload)
            identity = await self._draft_identity(s, d, draft_payload)
            reason = await self._eligibility_error(s, d, draft_payload)
            if reason is None:
                reason = await self._duplicate_error(s, d, identity)
            if reason:
                status = "cancelled"
                self._count_rejection(reason)
            else:
                status = "pending_publish"
            s.add(
                ContentPublishRecord(
                    publish_id=pid,
                    draft_id=draft_id,
                    event_id=draft_payload["event_id"],
                    status=status,
                    attempts=0,
                    created_at=now,
                    safe_error=reason,
                    payload=json.dumps(
                        {
                            "headline": draft_payload.get("headline", ""),
                            "final_rendered_text": draft_payload.get("final_rendered_text", ""),
                            **identity,
                            "material_fingerprint": identity["event_fingerprint"],
                            "editorial_provider": draft_payload.get("editorial_provider", ""),
                            "editorial_version": draft_payload.get("editorial_version", ""),
                            "content_angle": draft_payload.get("content_angle", ""),
                            "post_format": draft_payload.get("post_format", "analysis"),
                            "symbol": draft_payload.get("symbol", ""),
                            "event_type": draft_payload.get("event_type", ""),
                            "style": draft_payload.get("selected_style", ""),
                            "selected_evidence_ids": draft_payload.get(
                                "selected_evidence_ids", []
                            ),
                            "similarity_score": draft_payload.get("similarity_score", 0.0),
                            "humor_used": draft_payload.get("humor_used", False),
                            "response_code": None,
                            "share_link": None,
                        },
                        ensure_ascii=False,
                    ),
                )
            )
            await s.commit()
            return pid

    def _resolve_image_path(self, data):
        """Locate a reviewer-linked local PNG without trusting caller paths."""
        metadata = data.get("metadata") or {}
        chart = metadata.get("chart_studio") or {}
        candidates = [
            (chart.get("image_studio") or {}).get("image_url"),
            chart.get("image_url"),
            data.get("image_url"),
        ]
        studio = getattr(self.runtime, "image_studio", None)
        if studio is None:
            return None
        for url in candidates:
            if not isinstance(url, str) or "/" not in url:
                continue
            image_id = url.rsplit("/", 1)[-1].removesuffix(".png")
            path = studio.artifact_path(image_id)
            if path is not None:
                return path
        return None

    async def _generate_missing_image(self, data: dict, draft) -> str | None:
        """توليد صورة تحليلية تلقائيًا عندما لا توجد صورة مرفقة بالمسودة."""
        try:
            studio = getattr(self.runtime, "image_studio", None)
            chart = getattr(self.runtime, "chart_intelligence", None)
            if studio is None or chart is None:
                return None
            symbol = getattr(draft, "symbol", None) or data.get("symbol", "")
            market = data.get("market", "spot")
            ev=str(data.get('event_type') or getattr(draft,'event_type','') or '').upper()
            txt=str(data.get('final_rendered_text') or data.get('body') or '')
            lg='en' if txt and not any('\u0600'<=ch<='\u06ff' for ch in txt) else 'ar'
            if ev in ('ONCHAIN_PULSE','AI_TRADE_SCENARIO'):
                import hashlib as _hl
                studio.artifact_dir.mkdir(parents=True,exist_ok=True)
                if ev=='ONCHAIN_PULSE':
                    from app.engines.onchain_engine import fetch_onchain_snapshot
                    from app.pro_onchain_card import render_onchain_cover
                    oc=await asyncio.to_thread(fetch_onchain_snapshot,symbol)
                    png=await asyncio.to_thread(render_onchain_cover,symbol,oc or {},lg)
                else:
                    from app.pro_trade_card import render_trade_cover
                    rp,_=await chart.generate(symbol,market,'4h')
                    png=await asyncio.to_thread(render_trade_cover,rp or {'symbol':symbol,'interval':'4h'},(data.get('card_scenario') or data.get('trade_scenario')) or {},None,lg)
                op=studio.artifact_dir/f'{_hl.sha256((ev+':'+symbol+':'+str(getattr(draft,'draft_id',''))).encode()).hexdigest()}.png';op.write_bytes(png);return str(op)
            report, chart_png = await chart.generate(symbol, market, "4h")
            if not chart_png or not report:
                return None
            capabilities = studio.capabilities()
            providers = capabilities.get("available", [])
            cover = None
            if "configured_http" in providers:
                image_type, image_prompt = self._ai_visual_plan(data, symbol)
                cover = await asyncio.to_thread(
                    studio.create_ai_visual,
                    image_type,
                    image_prompt,
                    report=report,
                    chart_png=chart_png,
                )
            if cover is None:
                cover = await asyncio.to_thread(
                    studio.create_chart_cover, report, chart_png
                )
            if not isinstance(cover, dict):
                return None
            image_id = cover.get("image_id")
            if image_id:
                return studio.artifact_path(image_id)
            return None
        except Exception:
            return None

    @staticmethod
    def _ai_visual_plan(data: dict, symbol: str) -> tuple[str, str]:
        """يستخرج خطة الصورة التي ولّدها الذكاء الاصطناعي مع تنظيف آمن.

        يعيد (image_type, image_prompt)؛ ويرجع إلى الوصف الافتراضي عند الغياب أو
        عدم الصلاحية، مع فحص طول image_prompt بين 3 و500 حرف.
        """
        default_prompt = (
            f"Sleek dark navy and teal institutional crypto market background for "
            f"{symbol}, subtle glowing abstract geometric liquidity waves, studio "
            f"lighting, clean minimalist depth"
        )
        metadata = data.get("metadata") if isinstance(data, dict) else None
        plan = metadata.get("ai_visual_plan") if isinstance(metadata, dict) else None
        if not isinstance(plan, dict):
            return "market_sentiment", default_prompt
        image_type = str(plan.get("image_type", "") or "").strip()
        if image_type not in IMAGE_TYPES:
            image_type = "market_sentiment"
        image_prompt = str(plan.get("image_prompt", "") or "").strip()
        # تنظيف: إزالة أحرف التحكم وتقليم المسافات.
        image_prompt = re.sub(r"[\x00-\x1f\x7f]", " ", image_prompt).strip()
        if not 3 <= len(image_prompt) <= 500:
            image_prompt = default_prompt
        return image_type, image_prompt

    def _count_rejection(self, reason):
        key = {
            "duplicate_draft": "duplicate_draft_rejections",
            "duplicate_event": "duplicate_event_rejections",
            "duplicate_final_hash": "duplicate_hash_rejections",
            "duplicate_event_fingerprint": "materially_duplicated_rejections",
            "materially_duplicated": "materially_duplicated_rejections",
            "stale_draft": "stale_rejections",
            "stale_event": "stale_rejections",
        }.get(reason)
        if key:
            self.metrics[key] += 1

    def _record_pacing_gate(self, gate):
        self.metrics["published_today"] = gate["published_today"]
        self.metrics["scheduler_state"] = gate["reason"] or "ready"
        self.metrics["next_publish_at"] = (
            gate["next_publish_at"].isoformat()
            if gate["next_publish_at"]
            else None
        )
        self._pacing_status_refreshed = True

    async def publish(self, publish_id):
        lock = self._locks.setdefault(publish_id, asyncio.Lock())
        async with lock, self._rate:
            async with self.runtime.database._write_lock, self.runtime.database.sessions() as s:
                row = await s.scalar(
                    select(ContentPublishRecord).where(
                        ContentPublishRecord.publish_id == publish_id
                    )
                )
                draft = (
                    await s.scalar(
                        select(ContentDraftRecord).where(
                            ContentDraftRecord.draft_id == row.draft_id
                        )
                    )
                    if row
                    else None
                )
                if not row or not draft:
                    raise ValueError("publish_not_found")
                if row.status == "published":
                    return {
                        "status": "published",
                        "post_id": row.platform_post_id,
                        "duplicate_prevented": True,
                    }
                if row.status == "cancelled":
                    return {
                        "status": "cancelled",
                        "safe_error": row.safe_error,
                        "duplicate_prevented": True,
                    }
                data = json.loads(draft.payload)
                identity = await self._draft_identity(s, draft, data)
                reason = await self._eligibility_error(s, draft, data)
                if reason is None:
                    reason = await self._duplicate_error(s, draft, identity, publish_id)
                if reason:
                    row.status = "cancelled"
                    row.safe_error = reason
                    self._count_rejection(reason)
                    await s.commit()
                    return {"status": row.status, "safe_error": reason}
                if not self.enabled:
                    row.status = "publish_failed"
                    row.safe_error = "publisher_disabled"
                    await s.commit()
                    return {"status": row.status}
                gate = await self._publishing_gate(
                    s, symbol=draft.symbol
                )
                self._record_pacing_gate(gate)
                if gate["reason"]:
                    return {
                        "status": row.status,
                        "safe_error": gate["reason"],
                        "next_publish_at": self.metrics["next_publish_at"],
                    }
                key = self._key()
                if not key:
                    row.status = "publish_failed"
                    row.safe_error = "publisher_credential_unavailable"
                    await s.commit()
                    return {"status": row.status, "safe_error": row.safe_error}
                row.status = "publishing"
                row.attempts += 1
                await s.commit()
                attempt = row.attempts
                try:
                    text = data["final_rendered_text"]
                    expected_hash = data["final_rendered_hash"]
                    text.encode("utf-8", errors="strict")
                    if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected_hash:
                        raise ValueError("final_text_hash_mismatch")
                except (KeyError, UnicodeError, ValueError):
                    row.status = "cancelled"
                    row.safe_error = "final_rendered_text_invalid"
                    await s.commit()
                    return {"status": row.status, "safe_error": row.safe_error}
            node = Path("runtime/node-v24.18.0-win-x64/node.exe")
            script = Path("app/square_publisher/publish_utf8.mjs")
            image_path = None
            if self.image_posts_enabled and self._has_available_image_provider():
                image_path = self._resolve_image_path(data)
                if image_path is None:
                    image_path = await self._generate_missing_image(data, draft)
                if image_path is not None:
                    script = Path("app/square_publisher/publish_image_utf8.mjs")
                else:
                    self.metrics["image_missing_fallbacks"] += 1
            env = os.environ.copy()
            env["BINANCE_SQUARE_OPENAPI_KEY"] = key
            started = datetime.now(UTC)
            safe_error = None
            post_id = None
            share_link = None
            response_code = None
            used_attempts = 0
            text_file = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", newline="\n", suffix=".txt", delete=False
                ) as handle:
                    handle.write(text)
                    text_file = handle.name
                for retry_index in range(self.max_network_attempts):
                    used_attempts += 1
                    try:
                        proc = await asyncio.create_subprocess_exec(
                            str(node),
                            str(script),
                            "--text-file",
                            text_file,
                            *(("--image", str(image_path)) if image_path else ()),
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                            env=env,
                        )
                        out, err = await asyncio.wait_for(proc.communicate(), timeout=45)
                        try:
                            output = (out + err).decode("utf-8", errors="strict")
                        except UnicodeDecodeError:
                            safe_error = "subprocess_output_invalid_utf8"
                            break
                        if not proc.returncode:
                            match = re.search(r"^ID:\s*(.+)$", output, re.MULTILINE)
                            post_id = (
                                match.group(1).strip()
                                if match and match.group(1).strip() != "unavailable"
                                else None
                            )
                            link_match = re.search(r"^Link:\s*(.+)$", output, re.MULTILINE)
                            share_link = (
                                link_match.group(1).strip()
                                if link_match
                                and link_match.group(1).strip() != "unavailable"
                                else None
                            )
                            safe_error = None
                            break
                        code = (re.search(r"API error \[([^]]+)]", output) or [None, "unknown"])[1]
                        if code in AUTH_CODES:
                            safe_error = "authentication_failed"
                            self.metrics["authentication_errors"] += 1
                            break
                        if code == "429" or "429" in output:
                            safe_error = "platform_rate_limited"
                            self.metrics["platform_rate_limit_errors"] += 1
                            if retry_index + 1 < self.max_network_attempts:
                                await asyncio.sleep(self.retry_backoff_seconds * 2**retry_index)
                                continue
                            break
                        if code != "unknown":
                            safe_error = f"platform_error_{code}"
                            break
                        safe_error = "network_failed"
                        self.metrics["network_errors"] += 1
                    except (TimeoutError, OSError):
                        safe_error = "network_failed"
                        self.metrics["network_errors"] += 1
                    if (self.retry_network_errors
                            and retry_index + 1 < self.max_network_attempts):
                        await asyncio.sleep(self.retry_backoff_seconds * 2**retry_index)
                    elif safe_error == "network_failed":
                        break
            finally:
                if text_file:
                    Path(text_file).unlink(missing_ok=True)
                env.pop("BINANCE_SQUARE_OPENAPI_KEY", None)
                key = ""
            async with self.runtime.database._write_lock, self.runtime.database.sessions() as s:
                row = await s.scalar(
                    select(ContentPublishRecord).where(
                        ContentPublishRecord.publish_id == publish_id
                    )
                )
                row.attempts += used_attempts - 1
                row.status = (
                    "published" if safe_error is None
                    else "retry_scheduled"
                    if safe_error == "network_failed" and self.retry_network_errors
                    else "publish_failed"
                )
                row.platform_post_id = post_id
                row.safe_error = safe_error
                row.published_at = datetime.now(UTC) if safe_error is None else None
                stored_payload = json.loads(row.payload)
                stored_payload.update(
                    {"response_code": response_code, "share_link": share_link}
                )
                row.payload = json.dumps(stored_payload, ensure_ascii=False)
                s.add(
                    ContentPublishAttemptRecord(
                        publish_id=publish_id,
                        attempt=attempt + used_attempts - 1,
                        status=row.status,
                        safe_error=safe_error,
                        created_at=started,
                    )
                )
                await s.commit()
            self.metrics["attempts"] += 1
            self.metrics["published"] += int(safe_error is None)
            self.metrics["published_today"] += int(safe_error is None)
            self.metrics["failed"] += int(safe_error is not None)
            self.metrics["last_error"] = safe_error
            self.metrics["last_publish_at"] = (
                datetime.now(UTC).isoformat() if safe_error is None else None
            )
            self.metrics["last_platform_post_id"] = post_id if safe_error is None else None
            if safe_error is None and image_path is not None:
                self.metrics["image_posts"] += 1
            if safe_error is None:
                self._publish_times.append(datetime.now(UTC).timestamp())
                self._network_retry_after.pop(publish_id, None)
                notifier = getattr(self.runtime, 'notifier', None)
                if notifier is not None and getattr(notifier, 'enabled', False):
                    await notifier.publish_post(text, image_path)
            elif safe_error == "network_failed" and self.retry_network_errors:
                # Preserve the fresh approved draft across a temporary outage,
                # but avoid hammering the platform every two seconds.
                self._network_retry_after[publish_id] = time.monotonic() + 30
            return {
                "status": "published" if safe_error is None else "publish_failed",
                "post_id": post_id,
                "share_link": share_link,
                "response_code": response_code,
                "safe_error": safe_error,
            }

    async def cancel(self, publish_id: str):
        async with self.runtime.database._write_lock, self.runtime.database.sessions() as s:
            row = await s.scalar(select(ContentPublishRecord).where(
                ContentPublishRecord.publish_id == publish_id))
            if not row:
                raise ValueError("publish_not_found")
            if row.status == "published":
                raise ValueError("published_record_cannot_be_cancelled")
            row.status = "cancelled"
            row.safe_error = "cancelled_by_operator"
            await s.commit()
        return {"status": "cancelled", "publish_id": publish_id}

    async def list(self, limit=100, offset=0):
        async with self.runtime.database.sessions() as s:
            rows = (
                await s.scalars(
                    select(ContentPublishRecord)
                    .order_by(ContentPublishRecord.created_at.desc())
                    .offset(max(offset, 0))
                    .limit(limit)
                )
            ).all()
        async with self.runtime.database.sessions() as s:
            analytics = (
                await s.scalars(
                    select(ContentPublishAnalyticsRecord).where(
                        ContentPublishAnalyticsRecord.publish_id.in_(
                            [r.publish_id for r in rows]
                        )
                    )
                )
            ).all() if rows else []
        analytics_by_publish = {row.publish_id: row for row in analytics}
        return [
            {
                "publish_id": r.publish_id,
                "draft_id": r.draft_id,
                "event_id": r.event_id,
                "status": r.status,
                "attempts": r.attempts,
                "platform_post_id": r.platform_post_id,
                "last_error": r.safe_error,
                "created_at": r.created_at,
                "published_at": r.published_at,
                "analytics": self._analytics_payload(
                    analytics_by_publish.get(r.publish_id)
                ),
                **json.loads(r.payload),
            }
            for r in rows
        ]

    @staticmethod
    def _analytics_payload(row):
        if row is None:
            return None
        return {
            "views": row.views,
            "likes": row.likes,
            "comments": row.comments,
            "shares": row.shares,
            "collected_at": SquarePublisherService._aware(row.collected_at).isoformat(),
            "updated_at": SquarePublisherService._aware(row.updated_at).isoformat(),
        }

    async def record_analytics(
        self, publish_id: str, *, views: int | None, likes: int | None,
        comments: int | None, shares: int | None, collected_at: datetime,
    ) -> dict:
        """Upsert one manual snapshot; this never contacts the publishing platform."""
        now = datetime.now(UTC)
        async with self.runtime.database._write_lock, self.runtime.database.sessions() as session:
            publish = await session.scalar(
                select(ContentPublishRecord).where(
                    ContentPublishRecord.publish_id == publish_id
                )
            )
            if publish is None:
                raise ValueError("publish_not_found")
            if publish.status != "published":
                raise ValueError("analytics_requires_published_post")
            row = await session.scalar(
                select(ContentPublishAnalyticsRecord).where(
                    ContentPublishAnalyticsRecord.publish_id == publish_id
                )
            )
            if row is None:
                row = ContentPublishAnalyticsRecord(
                    publish_id=publish_id,
                    views=views,
                    likes=likes,
                    comments=comments,
                    shares=shares,
                    collected_at=collected_at,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.views = views
                row.likes = likes
                row.comments = comments
                row.shares = shares
                row.collected_at = collected_at
                row.updated_at = now
            await session.commit()
            return self._analytics_payload(row)

    def health(self):
        return {
            "enabled": self.enabled,
            "configured": bool(self._key()),
            "publisher_active": bool(self.enabled and self.runtime.running),
            "image_posts_enabled": self.image_posts_enabled,
            "publishing_capabilities": {
                "text_post": True,
                "image_post": self.image_posts_enabled,
                "article": False,
                "video": False,
                "official_flow": "binance square-post skill (contentType 1 text/home with imageList, contentType 2 article with cover)",
            },
            **self.metrics,
        }

    async def status(self):
        """Return the last database-verified pacing state without rescanning."""
        if not self._pacing_status_refreshed:
            async with self.runtime.database.sessions() as session:
                gate = await self._publishing_gate(session, datetime.now(UTC))
            self._record_pacing_gate(gate)
        result = {**self._status_cache, **self.health()}
        result["published_today"] = self.metrics["published_today"]
        result.setdefault("published_total", self.metrics["published"])
        result.setdefault("publisher_queue_depth", 0)
        result.setdefault("publish_candidates", 0)
        result.setdefault("drafts_approved", 0)
        result.setdefault("eligible_events", 0)
        result["daily_post_limit"] = self.daily_post_limit
        result["global_cooldown_minutes"] = self.global_cooldown_minutes
        result["symbol_cooldown_minutes"] = self.symbol_cooldown_minutes
        result["publish_interval_seconds"] = self.global_cooldown_minutes * 60
        result["scheduler_state"] = self.metrics["scheduler_state"]
        result["next_publish_at"] = self.metrics["next_publish_at"]
        result["status_details_stale"] = not self._pacing_status_refreshed
        return result

    async def _status_from_database(self):
        now = datetime.now(UTC)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        async with self.runtime.database.sessions() as session:
            gate = await self._publishing_gate(session, now)
            published_today = await session.scalar(
                select(func.count()).select_from(ContentPublishRecord).where(
                    ContentPublishRecord.status == "published",
                    ~ContentPublishRecord.draft_id.like("rec-%"),
                    ContentPublishRecord.published_at >= day_start,
                    ContentPublishRecord.published_at < day_end,
                )
            )
            published_total = await session.scalar(
                select(func.count()).select_from(ContentPublishRecord).where(
                    ContentPublishRecord.status == "published"
                )
            )
            queue_depth = await session.scalar(
                select(func.count()).select_from(ContentPublishRecord).where(
                    ContentPublishRecord.status.in_(
                        {"pending_publish", "publishing", "retry_scheduled"}
                    )
                )
            )
            cutoff = now - timedelta(seconds=self.max_age)
            drafts_approved = await session.scalar(
                select(func.count()).select_from(ContentDraftRecord).where(
                    ContentDraftRecord.status == "approved_for_publishing",
                    ContentDraftRecord.generated_at >= cutoff,
                )
            )
            eligible_events = await session.scalar(
                select(func.count()).select_from(ContentEventRecord).where(
                    ContentEventRecord.status == "accepted"
                )
            )
        result = self.health()
        result["published_today"] = published_today or 0
        result["published_total"] = published_total or 0
        result["publisher_queue_depth"] = queue_depth or 0
        result["publish_candidates"] = result["publisher_queue_depth"]
        result["drafts_approved"] = drafts_approved or 0
        result["eligible_events"] = eligible_events or 0
        result["daily_post_limit"] = self.daily_post_limit
        result["global_cooldown_minutes"] = self.global_cooldown_minutes
        result["symbol_cooldown_minutes"] = self.symbol_cooldown_minutes
        result["publish_interval_seconds"] = self.global_cooldown_minutes * 60
        result["scheduler_state"] = gate["reason"] or "ready"
        result["next_publish_at"] = (
            gate["next_publish_at"].isoformat()
            if gate["next_publish_at"]
            else None
        )
        return result
