from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx

from app.content_engine.models import (
    MANUAL_REVIEW_ONLY_EVENT_TYPES,
    SQUARE_GROWTH_EVENT_TYPES,
    MarketContentEvent,
)
from app.content_engine.writer.engine import ComplianceGuard, ConsistencyChecker
from app.content_engine.writer.models import DraftFact
from app.content_engine.writer.trade_scenarios import (
    coin_tag,
    is_valid_trade_scenario,
    price_tokens,
    render_trade_scenario,
)

from .authorization import AuthorizationGuard, SlidingWindowLimiter
from .bot import TelegramBot
from .config import TelegramReviewConfig
from .formatter import evidence_text, facts_text, review_summary
from .keyboards import review_keyboard
from .models import ApprovalResult, ContentReview, ReviewDecision, ReviewStatus
from .repository import ReviewRepository

logger = logging.getLogger(__name__)


def _utc_datetime(value: str | datetime) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def draft_version(draft: dict) -> str:
    final_text = draft.get("final_rendered_text") or draft["full_text"]
    return hashlib.sha256(final_text.encode("utf-8", errors="strict")).hexdigest()[:16]


class TelegramReviewService:
    _polling_owner: object | None = None

    def __init__(self, runtime, config: TelegramReviewConfig):
        self.runtime, self.config = runtime, config
        self.repository = ReviewRepository(runtime.database)
        self.auth = AuthorizationGuard(config.allowed_user_ids, config.allowed_chat_ids)
        self.limiter = SlidingWindowLimiter()
        self.bot = TelegramBot(config.token) if config.token else None
        self._lock = asyncio.Lock()
        self._recent_symbols = {}
        self._recent_types = {}
        self.metrics = {
            "telegram_connected": False,
            "polling_active": False,
            "polling_instance_count": 0,
            "authorized_users_count": len(config.allowed_user_ids),
            "pending_reviews": 0,
            "approved_reviews": 0,
            "rejected_reviews": 0,
            "expired_reviews": 0,
            "notifications_sent": 0,
            "notifications_failed": 0,
            "callbacks_received": 0,
            "callbacks_rejected": 0,
            "unauthorized_attempts": 0,
            "regenerations_requested": 0,
            "last_update_at": None,
            "last_notification_at": None,
            "last_error": None,
            "queue_depth": 0,
            "review_processing_duration_ms": 0.0,
        }

    async def run(self):
        if TelegramReviewService._polling_owner is not None:
            self.metrics["last_error"] = "polling_owner_exists"
            return
        TelegramReviewService._polling_owner = self
        self.metrics["polling_active"] = True
        self.metrics["polling_instance_count"] = 1
        try:
            while self.runtime.running:
                if not self.config.active:
                    self.metrics["telegram_connected"] = False
                    await asyncio.sleep(2)
                    continue
                await self.scan_queue()
                try:
                    updates = await self.bot.updates()
                    self.metrics["telegram_connected"] = True
                    self.metrics["last_error"] = None
                    for update in updates:
                        await self.handle_update(update)
                except (httpx.HTTPError, TimeoutError) as exc:
                    self.metrics["telegram_connected"] = False
                    self.metrics["last_error"] = type(exc).__name__
                    await asyncio.sleep(5)
        finally:
            self.metrics["polling_active"] = False
            self.metrics["polling_instance_count"] = 0
            if TelegramReviewService._polling_owner is self:
                TelegramReviewService._polling_owner = None

    async def scan_queue(self):
        expired = await self.repository.expire_due()
        expired += await self._expire_ineligible_reviews()
        self.metrics["expired_reviews"] += expired
        if (
            self._lock.locked()
            or await self.repository.pending_count() >= self.config.maximum_pending_reviews
        ):
            return
        async with self._lock:
            now = datetime.now(UTC)
            operations = getattr(self.runtime, "operations", None)
            operation_values = getattr(operations, "values", {})
            auto_mode = (
                operation_values.get("publishing_mode") == "AUTO"
                and operation_values.get("auto_approval_enabled", False)
            )
            drafts = await self.runtime.content_writer.repository.list(
                limit=50,
                status="accepted",
                generated_after=now
                - timedelta(seconds=self.config.maximum_draft_age_seconds),
            )
            candidates = []
            for d in drafts:
                if auto_mode:
                    event_type = d.get("event_type")
                    if (
                        event_type not in MANUAL_REVIEW_ONLY_EVENT_TYPES
                        or event_type in SQUARE_GROWTH_EVENT_TYPES
                    ):
                        continue
                quality = await self.runtime.content_writer.repository.quality(d["draft_id"]) or {}
                event = await self.runtime.content_events.repository.get(d["event_id"])
                if (
                    not event
                    or d["status"] != "accepted"
                    or d["quality_score"] < self.config.minimum_quality_score
                    or d["engagement_score"] < self.config.minimum_engagement_score
                    or quality.get("originality_score", 0) < self.config.minimum_originality_score
                ):
                    continue
                if (
                    event["status"] != "accepted"
                    or event["event_score"] < self.config.minimum_event_score
                    or event["confidence_score"] < self.config.minimum_confidence_score
                ):
                    continue
                generated = _utc_datetime(d["generated_at"])
                age = (now - generated).total_seconds()
                if age > self.config.maximum_draft_age_seconds:
                    continue
                candidates.append(
                    (
                        event.get("novelty_score", 0)
                        + event["event_score"]
                        + event["confidence_score"]
                        + d["quality_score"],
                        d,
                        event,
                    )
                )
            for _, d, event in sorted(candidates, reverse=True, key=lambda x: x[0]):
                if await self.repository.pending_count() >= self.config.maximum_pending_reviews:
                    break
                if not self.limiter.allow(
                    "notifications", self.config.maximum_notifications_per_hour, 3600
                ):
                    break
                if d["symbol"] in self._recent_symbols and now - self._recent_symbols[
                    d["symbol"]
                ] < timedelta(minutes=60):
                    continue
                if d["event_type"] in self._recent_types and now - self._recent_types[
                    d["event_type"]
                ] < timedelta(minutes=30):
                    continue
                review = ContentReview(
                    review_id=f"review-{uuid4().hex}",
                    draft_id=d["draft_id"],
                    event_id=d["event_id"],
                    created_at=now,
                    expires_at=now + timedelta(minutes=self.config.review_expiry_minutes),
                    source_draft_generated_at=d["generated_at"],
                    source_event_time=d["source_event_time"],
                    draft_version=draft_version(d),
                    writer_version=d["writer_version"],
                    calculation_version=d["calculation_version"],
                    callback_nonce=secrets.token_hex(8),
                    metadata={
                        "event_score": event["event_score"],
                        "confidence_score": event["confidence_score"],
                        "conflicts": event.get("conflicting_evidence_count", 0),
                    },
                )
                if not await self.repository.create(review):
                    continue
                chat_id = next(iter(self.config.allowed_chat_ids))
                try:
                    await self.bot.send(chat_id, review_summary(d, event))
                    await self.bot.send(chat_id, d["full_text"], review_keyboard(review))
                    await self.repository.notification(review.review_id, chat_id, "sent")
                    self.metrics["notifications_sent"] += 1
                    self.metrics["last_notification_at"] = now.isoformat()
                    self._recent_symbols[d["symbol"]] = now
                    self._recent_types[d["event_type"]] = now
                except httpx.HTTPError as exc:
                    await self.repository.notification(review.review_id, chat_id, "failed")
                    self.metrics["notifications_failed"] += 1
                    logger.warning(
                        "telegram_review_notification_failed",
                        extra={
                            "review_id": review.review_id,
                            "error_type": type(exc).__name__,
                            "status_code": getattr(
                                getattr(exc, "response", None), "status_code", None
                            ),
                        },
                    )

    async def _expire_ineligible_reviews(self) -> int:
        now = datetime.now(UTC)
        invalid = []
        for review in await self.repository.list(
            limit=self.config.maximum_pending_reviews,
            statuses=["pending", "viewed", "deferred"],
        ):
            if review["review_status"] not in {"pending", "viewed", "deferred"}:
                continue
            draft = await self.runtime.content_writer.repository.get(review["draft_id"])
            event = await self.runtime.content_events.repository.get(review["event_id"])
            if (
                not draft
                or not event
                or draft["status"] not in {"awaiting_review", "under_review"}
                or event["status"] != "accepted"
                or (now - _utc_datetime(draft["generated_at"])).total_seconds()
                > self.config.maximum_draft_age_seconds
                or (now - _utc_datetime(event["event_time"])).total_seconds()
                > self.config.maximum_event_age_seconds
            ):
                invalid.append(review["review_id"])
        return await self.repository.expire_reviews(invalid)

    async def queue_draft(
        self,
        draft_id: str,
        *,
        maintain_queue: bool = True,
        draft: dict | None = None,
        event: dict | None = None,
        source: str = "streamlit_queue",
    ) -> dict:
        if maintain_queue:
            await self.repository.expire_due()
            await self._expire_ineligible_reviews()
        existing = await self.repository.active_for_draft(draft_id)
        if existing:
            return existing.model_dump(mode="json")
        if await self.repository.pending_count() >= self.config.maximum_pending_reviews:
            raise ValueError("review_queue_full")
        draft = draft or await self.runtime.content_writer.repository.get(draft_id)
        quality = await self.runtime.content_writer.repository.quality(draft_id) or {}
        event = event or (
            await self.runtime.content_events.repository.get(draft["event_id"])
            if draft
            else None
        )
        now = datetime.now(UTC)
        if (
            not draft
            or not event
            or draft["status"] != "accepted"
            or draft["quality_score"] < self.config.minimum_quality_score
            or draft["engagement_score"] < self.config.minimum_engagement_score
            or quality.get("originality_score", 0) < self.config.minimum_originality_score
            or event["status"] != "accepted"
            or event["event_score"] < self.config.minimum_event_score
            or event["confidence_score"] < self.config.minimum_confidence_score
            or (now - _utc_datetime(draft["generated_at"])).total_seconds()
            > self.config.maximum_draft_age_seconds
        ):
            raise ValueError("draft_did_not_pass_review_queue_policy")
        review = ContentReview(
            review_id=f"review-{uuid4().hex}",
            draft_id=draft_id,
            event_id=draft["event_id"],
            created_at=now,
            expires_at=now + timedelta(minutes=self.config.review_expiry_minutes),
            source_draft_generated_at=draft["generated_at"],
            source_event_time=draft["source_event_time"],
            draft_version=draft_version(draft),
            writer_version=draft["writer_version"],
            calculation_version=draft["calculation_version"],
            callback_nonce=secrets.token_hex(8),
            metadata={
                "event_score": event["event_score"],
                "confidence_score": event["confidence_score"],
                "conflicts": event.get("conflicting_evidence_count", 0),
                "source": source,
            },
        )
        if not await self.repository.create(review):
            raise ValueError("review_already_exists")
        return review.model_dump(mode="json")

    async def handle_update(self, update):
        if "callback_query" in update:
            await self.handle_callback(update["callback_query"])
            return
        msg = update.get("message") or {}
        user = (msg.get("from") or {}).get("id", 0)
        chat = (msg.get("chat") or {}).get("id", 0)
        if not self.auth.authorized(user, chat):
            self.metrics["unauthorized_attempts"] += 1
            await self.repository.failure("unauthorized_message", user, chat)
            return
        command = (msg.get("text") or "").split()[0].split("@")[0]
        responses = {
            "/start": "خدمة مراجعة المحتوى متصلة.",
            "/help": "الأزرار تتيح الاعتماد أو الرفض أو طلب نسخة أو عرض الأدلة والحقائق أو التأجيل. لا يوجد نشر.",
            "/writer_status": json.dumps(self.health(), ensure_ascii=False),
        }
        if command in {"/reviews", "/approved", "/rejected"}:
            status = {"/reviews": "pending", "/approved": "approved", "/rejected": "rejected"}[
                command
            ]
            rows = await self.repository.list(status, 10)
            responses[command] = (
                "\n".join(
                    f"{x['review_id'][:17]} — {x['draft_id'][:17]} — {x['review_status']}"
                    for x in rows
                )
                or "لا توجد عناصر."
            )
        await self.bot.send(chat, responses.get(command, "أمر غير متاح. استخدم /help"))

    async def handle_callback(self, query):
        start = time.perf_counter()
        self.metrics["callbacks_received"] += 1
        user = (query.get("from") or {}).get("id", 0)
        msg = query.get("message") or {}
        chat = (msg.get("chat") or {}).get("id", 0)
        if not self.auth.authorized(user, chat) or not self.limiter.allow(
            ("callback", user), self.config.maximum_callbacks_per_minute_per_user
        ):
            self.metrics["callbacks_rejected"] += 1
            self.metrics["unauthorized_attempts"] += 1
            await self.repository.failure("unauthorized_callback", user, chat)
            return
        try:
            prefix, action, short, nonce, version = (query.get("data") or "").split(":")
            if prefix != "r" or version != "1":
                raise ValueError
            review = await self.repository.get(short_id=short)
            if not review or not secrets.compare_digest(review.callback_nonce[:8], nonce):
                raise ValueError
            result = await self.perform(action, review, user, chat)
            await self.bot.answer(query["id"], result.message)
        except (ValueError, KeyError):
            self.metrics["callbacks_rejected"] += 1
            await self.repository.failure("invalid_callback", user, chat)
            if query.get("id"):
                await self.bot.answer(query["id"], "طلب قديم أو غير صالح.")
        finally:
            self.metrics["review_processing_duration_ms"] = round(
                (time.perf_counter() - start) * 1000, 2
            )

    async def ensure_streamlit_review(self, draft_id: str, user: int, chat: int):
        authorization = self.auth.check(user, chat, "streamlit")
        if not authorization["authorized"]:
            self.metrics["unauthorized_attempts"] += 1
            await self.repository.failure("unauthorized_streamlit", user, chat)
            raise PermissionError("reviewer_not_authorized")
        existing = await self.repository.active_for_draft(draft_id)
        if existing:
            return existing
        draft = await self.runtime.content_writer.repository.get(draft_id)
        if not draft or draft.get("status") != "accepted":
            raise ValueError("draft_not_eligible")
        event = await self.runtime.content_events.repository.get(draft["event_id"])
        if not event or event.get("status") != "accepted":
            raise ValueError("event_not_eligible")
        now = datetime.now(UTC)
        review = ContentReview(
            review_id=f"review-{uuid4().hex}",
            draft_id=draft_id,
            event_id=draft["event_id"],
            created_at=now,
            expires_at=now + timedelta(minutes=self.config.review_expiry_minutes),
            source_draft_generated_at=draft["generated_at"],
            source_event_time=draft["source_event_time"],
            draft_version=draft_version(draft),
            writer_version=draft["writer_version"],
            calculation_version=draft["calculation_version"],
            callback_nonce=secrets.token_hex(8),
            metadata={
                "event_score": event["event_score"],
                "confidence_score": event["confidence_score"],
                "conflicts": event.get("conflicting_evidence_count", 0),
                "source": "streamlit",
            },
        )
        if not await self.repository.create(review):
            raise ValueError("review_already_exists")
        return review

    def streamlit_identity(self) -> dict:
        user = min(self.config.allowed_user_ids) if self.config.allowed_user_ids else 0
        context = min(self.config.allowed_chat_ids) if self.config.allowed_chat_ids else 0
        return self.auth.check(user, context, "streamlit")

    async def streamlit_action(self, draft_id: str, action: str, user: int, chat: int):
        review = await self.ensure_streamlit_review(draft_id, user, chat)
        if action == "evidence":
            return {
                "status": review.review_status.value,
                "items": await self.runtime.content_events.repository.evidence(review.event_id),
            }
        if action == "facts":
            return {
                "status": review.review_status.value,
                "items": await self.runtime.content_writer.repository.facts(review.draft_id),
            }
        action_code = {"approve": "a", "reject": "x", "rewrite": "p", "preferred": "v"}[action]
        result = await self.perform(action_code, review, user, chat)
        return result.model_dump(mode="json")

    async def save_streamlit_edit(
        self, draft_id: str, user: int, chat: int, headline: str, body: str,
        hashtags: list[str], expected_version: str | None = None,
        expected_hash: str | None = None,
    ) -> dict:
        review = await self.ensure_streamlit_review(draft_id, user, chat)
        now = datetime.now(UTC)
        if review.expires_at < now:
            raise ValueError("review_expired")
        headline = headline.strip()
        body = body.strip()
        hashtags = list(dict.fromkeys(tag.strip() for tag in hashtags if tag.strip()))
        if not 3 <= len(headline) <= 180 or not 20 <= len(body) <= 5000:
            raise ValueError("editor_content_length_invalid")
        if len(hashtags) > 10 or any(not re.fullmatch(r"#[^\s#]{1,40}", tag) for tag in hashtags):
            raise ValueError("hashtags_invalid")
        draft = await self.runtime.content_writer.repository.get(draft_id)
        event_data = await self.runtime.content_events.repository.get(review.event_id)
        if not draft or not event_data or event_data.get("status") != "accepted":
            raise ValueError("draft_not_eligible")
        current_version = draft_version(draft)
        current_hash = draft.get("final_rendered_hash") or hashlib.sha256(
            (draft.get("final_rendered_text") or draft["full_text"]).encode("utf-8")
        ).hexdigest()
        if ((expected_version and expected_version != current_version)
                or (expected_hash and expected_hash != current_hash)):
            raise ValueError("editor_version_conflict")
        facts_data = await self.runtime.content_writer.repository.facts(draft_id)
        facts = [DraftFact(**fact) for fact in facts_data]
        event = MarketContentEvent(**event_data)
        trade_scenario = draft.get("trade_scenario")
        if trade_scenario:
            if not is_valid_trade_scenario(
                trade_scenario,
                symbol=draft.get("symbol"),
                market=draft.get("market"),
                event_id=review.event_id,
            ):
                raise ValueError("trade_scenario_invalid")
            body = body.split("\n\nسيناريو صفقة مقترح", 1)[0].strip()
            body = "\n\n".join(
                part for part in (body, render_trade_scenario(trade_scenario)) if part
            )
        full_text = "\n\n".join(part for part in (headline, body, " ".join(hashtags)) if part)
        full_text.encode("utf-8", errors="strict")
        edit_hash = hashlib.sha256(full_text.encode("utf-8", errors="strict")).hexdigest()
        await self.repository.editor_audit(
            draft_id, current_version, edit_hash, full_text, False, "pending_validation")
        violations = ComplianceGuard().check(
            full_text,
            bool(event.conflicting_evidence_count),
            allow_trade_scenario=bool(trade_scenario),
        ) + ConsistencyChecker().check(
            full_text, facts, event, price_tokens(trade_scenario)
        )
        if violations:
            safe_code = violations[0]
            await self.repository.editor_audit(
                draft_id, current_version, edit_hash, full_text, False, safe_code)
            raise ValueError(f"editor_validation_failed:{safe_code}")
        quality = await self.runtime.content_writer.repository.quality(draft_id) or {}
        quality.update({"factual_score": 100, "compliance_score": 100})
        draft.update(
            {
                "headline": headline,
                "body": body,
                "hashtags": hashtags,
                "full_text": full_text,
                "final_rendered_text": full_text,
                "final_rendered_hash": hashlib.sha256(
                    full_text.encode("utf-8", errors="strict")
                ).hexdigest(),
                "final_unicode_check": True,
                "factual_score": 100,
                "compliance_score": 100,
                "status": "awaiting_review",
                "rejection_reasons": [],
            }
        )
        review.draft_version = draft_version(draft)
        review.metadata["edited_in_streamlit"] = True
        review.metadata["edited_at"] = now.isoformat()
        await self.repository.save_editor_content(review, draft, quality)
        await self.repository.editor_audit(
            draft_id, review.draft_version, draft["final_rendered_hash"],
            full_text, True, None)
        return {
            "status": "awaiting_review",
            "message": "تم حفظ النص النهائي واجتاز فحوص الحقائق والامتثال.",
            "draft_version": review.draft_version,
        }

    async def approval_gate(self, review, draft, event):
        now = datetime.now(UTC)
        if review.review_status == ReviewStatus.APPROVED:
            return ApprovalResult(
                accepted=True,
                status=review.review_status,
                message="تم اعتمادها سابقًا.",
                idempotent=True,
            )
        if now > review.expires_at:
            return ApprovalResult(
                accepted=False, status=ReviewStatus.EXPIRED, message="انتهت صلاحية المراجعة."
            )
        if draft.get("status") in {"superseded", "review_expired"}:
            return ApprovalResult(
                accepted=False, status=ReviewStatus.INVALIDATED, message="المسودة لم تعد صالحة."
            )
        if (
            now - _utc_datetime(draft["generated_at"])
        ).total_seconds() > self.config.maximum_draft_age_seconds or (
            now - _utc_datetime(event["event_time"])
        ).total_seconds() > self.config.maximum_event_age_seconds:
            return ApprovalResult(
                accepted=False,
                status=ReviewStatus.EXPIRED,
                message="المسودة أو الحدث قديم؛ اطلب نسخة حديثة.",
            )
        trade_scenario = draft.get("trade_scenario")
        if trade_scenario and (
            not is_valid_trade_scenario(
                trade_scenario,
                symbol=draft.get("symbol"),
                market=draft.get("market"),
                event_id=review.event_id,
            )
            or now > _utc_datetime(trade_scenario["expires_at"])
            or coin_tag(trade_scenario)
            not in (draft.get("final_rendered_text") or "")
        ):
            return ApprovalResult(
                accepted=False,
                status=ReviewStatus.INVALIDATED,
                message="انتهت صلاحية سيناريو الصفقة أو فشل التحقق منه؛ اطلب مسحًا جديدًا.",
            )
        facts = await self.runtime.content_writer.repository.facts(draft["draft_id"])
        quality = await self.runtime.content_writer.repository.quality(draft["draft_id"]) or {}
        valid = (
            all(f.get("verification_status") == "verified" for f in facts)
            and draft.get("factual_score") == 100
            and draft.get("compliance_score") == 100
            and quality.get("factual_score") == 100
            and quality.get("compliance_score") == 100
        )
        changed = (
            abs(event["event_score"] - review.metadata["event_score"])
            > self.config.maximum_score_change
            or abs(event["confidence_score"] - review.metadata["confidence_score"])
            > self.config.maximum_confidence_change
            or (
                self.config.invalidate_on_new_conflict
                and event.get("conflicting_evidence_count", 0) > review.metadata["conflicts"]
            )
        )
        if not valid or changed or draft_version(draft) != review.draft_version:
            return ApprovalResult(
                accepted=False,
                status=ReviewStatus.INVALIDATED,
                message="فشلت إعادة التحقق؛ اطلب نسخة حديثة.",
            )
        return ApprovalResult(
            accepted=True,
            status=ReviewStatus.APPROVED,
            message="تم اعتماد المسودة لتكون جاهزة للمرحلة القادمة. لم يتم نشرها على Binance Square.",
        )

    async def perform(self, action, review, user, chat):
        draft = await self.runtime.content_writer.repository.get(review.draft_id)
        event = await self.runtime.content_events.repository.get(review.event_id)
        if not draft or not event:
            return ApprovalResult(
                accepted=False, status=ReviewStatus.INVALIDATED, message="المراجعة غير متاحة."
            )
        if action == "a":
            gate = await self.approval_gate(review, draft, event)
            review.review_status = gate.status
            await self.repository.decide(
                review,
                "approved_for_publishing"
                if gate.accepted
                else "review_expired"
                if gate.status == ReviewStatus.EXPIRED
                else "accepted",
                user,
                chat,
                ReviewDecision.APPROVE.value,
            )
            return gate
        if action == "x":
            review.review_status = ReviewStatus.REJECTED
            await self.repository.decide(
                review,
                "rejected_by_reviewer",
                user,
                chat,
                ReviewDecision.REJECT.value,
                "without_reason",
            )
            return ApprovalResult(
                accepted=True, status=review.review_status, message="تم رفض المسودة."
            )
        if action == "e":
            await self.bot.send(
                chat,
                evidence_text(
                    await self.runtime.content_events.repository.evidence(review.event_id)
                ),
            )
            return ApprovalResult(
                accepted=True, status=review.review_status, message="تم عرض الأدلة."
            )
        if action == "f":
            await self.bot.send(
                chat,
                facts_text(await self.runtime.content_writer.repository.facts(review.draft_id)),
            )
            return ApprovalResult(
                accepted=True, status=review.review_status, message="تم عرض الحقائق."
            )
        if action == "v":
            await self.repository.set_preferred(review.event_id, review.draft_id)
            return ApprovalResult(
                accepted=True,
                status=review.review_status,
                message="تم اختيار النسخة المفضلة دون نشرها.",
            )
        if action == "d":
            review.review_status = ReviewStatus.DEFERRED
            review.expires_at = datetime.now(UTC) + timedelta(minutes=10)
            await self.repository.decide(
                review, "under_review", user, chat, ReviewDecision.DEFER.value, "10m"
            )
            return ApprovalResult(
                accepted=True, status=review.review_status, message="تم التأجيل 10 دقائق."
            )
        options = {
            "q": (None, "SHORT"),
            "p": ("PROFESSIONAL_ANALYTICAL", None),
            "g": ("ENGAGING", None),
            "h": ("PROFESSIONAL_HUMOR", None),
            "n": ("PROFESSIONAL_ANALYTICAL", None),
        }
        if action in options:
            style, length = options[action]
            new = await self.runtime.content_writer.generate(
                review.event_id, style, length, "telegram_review"
            )
            self.metrics["regenerations_requested"] += 1
            review.review_status = ReviewStatus.REVISION_REQUESTED
            await self.repository.decide(
                review, "revision_requested", user, chat, ReviewDecision.REGENERATE.value, action
            )
            return ApprovalResult(
                accepted=True,
                status=review.review_status,
                message=f"تم إنشاء نسخة جديدة {new.draft_id[:14]} للمراجعة.",
            )
        return ApprovalResult(
            accepted=False,
            status=review.review_status,
            message="اختر أسلوبًا محددًا من النسخ المتاحة.",
        )

    def health(self):
        self.metrics["last_update_at"] = datetime.now(UTC).isoformat()
        return {
            "enabled": self.config.active,
            "configured": bool(self.config.token),
            **self.metrics,
        }
