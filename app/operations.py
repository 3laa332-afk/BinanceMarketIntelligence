from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.content_engine.models import (
    MANUAL_REVIEW_ONLY_EVENT_TYPES,
    SQUARE_GROWTH_EVENT_TYPES,
)
from app.square_publisher.service import ACTIONABILITY_BY_EVENT, CONTENT_CATEGORY_BY_EVENT
from app.storage.database import OperationsAuditRecord, RuntimeSettingRecord
from app.telegram_review.models import ContentReview, ReviewDecision, ReviewStatus

AUTO_APPROVAL_CYCLE_TIMEOUT_SECONDS = 60

DEFAULTS = {
    "publisher_enabled": False,
    "publishing_mode": "MANUAL_REVIEW",
    "auto_approval_enabled": True,
    "require_review_in_manual_mode": True,
    "publish_text_enabled": True,
    "retry_network_errors": True,
    "maximum_network_retries": 3,
    "retry_backoff_seconds": 2,
    "freshness_draft_seconds": 300,
    "freshness_event_seconds": 300,
    "duplicate_detection_enabled": True,
    "duplicate_text_normalization_enabled": True,
    "duplicate_event_fingerprint_enabled": True,
    "allow_same_symbol_different_event": True,
    "log_payload_hash": True,
    "telegram_review_enabled": True,
    "writer_enabled": True,
}
MODES = {"AUTO", "MANUAL_REVIEW", "PAUSED"}
SECRET_MARKERS = ("token", "secret", "password", "api_key", "credential")
logger = logging.getLogger(__name__)


def validate_setting(key: str, value):
    if key not in DEFAULTS or any(marker in key.casefold() for marker in SECRET_MARKERS):
        raise ValueError("runtime_setting_not_allowed")
    expected = type(DEFAULTS[key])
    if expected is bool and not isinstance(value, bool):
        raise ValueError("runtime_setting_invalid_type")
    if expected is int and (not isinstance(value, int) or isinstance(value, bool)):
        raise ValueError("runtime_setting_invalid_type")
    if key == "publishing_mode" and value not in MODES:
        raise ValueError("publishing_mode_invalid")
    ranges = {
        "maximum_network_retries": (0, 5),
        "retry_backoff_seconds": (1, 60),
        "freshness_draft_seconds": (60, 900),
        "freshness_event_seconds": (60, 900),
    }
    if key in ranges and not ranges[key][0] <= value <= ranges[key][1]:
        raise ValueError("runtime_setting_out_of_range")
    return value


class OperationsService:
    def __init__(self, runtime):
        self.runtime = runtime
        self.values = dict(DEFAULTS)
        self.values["publisher_enabled"] = bool(runtime.square_publisher.enabled)
        self.values["writer_enabled"] = bool(runtime.content_writer.config.enabled)
        self.values["telegram_review_enabled"] = bool(runtime.telegram_review.config.enabled)
        self._lock = asyncio.Lock()
        self.auto_worker_last_error = None
        self.auto_worker_last_cycle_at = None
        self.auto_worker_failures = 0
        self.auto_skip_reasons = Counter()
        self.auto_last_skip_reason = None

    async def initialize(self):
        async with self.runtime.database.sessions() as session:
            rows = (await session.scalars(select(RuntimeSettingRecord))).all()
        for row in rows:
            if row.key in DEFAULTS:
                self.values[row.key] = json.loads(row.value)
        self.apply()

    def apply(self):
        mode = self.values["publishing_mode"]
        self.runtime.square_publisher.enabled = bool(
            self.values["publisher_enabled"] and mode != "PAUSED"
        )
        self.runtime.square_publisher.max_age = self.values["freshness_draft_seconds"]
        self.runtime.square_publisher.max_network_attempts = self.values[
            "maximum_network_retries"
        ] + 1
        self.runtime.square_publisher.retry_backoff_seconds = self.values[
            "retry_backoff_seconds"
        ]
        self.runtime.square_publisher.retry_network_errors = self.values[
            "retry_network_errors"
        ]
        self.runtime.square_publisher.duplicate_detection_enabled = self.values[
            "duplicate_detection_enabled"
        ]
        self.runtime.square_publisher.duplicate_text_normalization_enabled = self.values[
            "duplicate_text_normalization_enabled"
        ]
        self.runtime.square_publisher.duplicate_event_fingerprint_enabled = self.values[
            "duplicate_event_fingerprint_enabled"
        ]
        self.runtime.content_writer.config = replace(
            self.runtime.content_writer.config,
            enabled=bool(self.values["writer_enabled"] and mode != "PAUSED"),
        )
        self.runtime.telegram_review.config = replace(
            self.runtime.telegram_review.config,
            enabled=bool(self.values["telegram_review_enabled"]),
            maximum_draft_age_seconds=self.values["freshness_draft_seconds"],
            maximum_event_age_seconds=self.values["freshness_event_seconds"],
        )

    async def audit(self, action, actor, source="streamlit", object_id=None,
                    success=True, before=None, after=None, safe_error_code=None):
        safe = {"before": before, "after": after}
        async with self.runtime.database._write_lock, self.runtime.database.sessions() as session:
            session.add(OperationsAuditRecord(
                audit_id=f"audit-{uuid4().hex}", action=action, actor=str(actor),
                source=source, object_id=object_id, success=int(success),
                safe_error_code=safe_error_code, created_at=datetime.now(UTC),
                payload=json.dumps(safe, ensure_ascii=False, default=str),
            ))
            await session.commit()

    async def update(self, changes: dict, actor: str):
        checked = {key: validate_setting(key, value) for key, value in changes.items()}
        async with self._lock:
            before = {key: self.values[key] for key in checked}
            now = datetime.now(UTC)
            async with self.runtime.database._write_lock, self.runtime.database.sessions() as session:
                for key, value in checked.items():
                    row = await session.scalar(select(RuntimeSettingRecord).where(
                        RuntimeSettingRecord.key == key))
                    if row is None:
                        row = RuntimeSettingRecord(key=key)
                        session.add(row)
                    row.value = json.dumps(value, ensure_ascii=False)
                    row.value_type = type(DEFAULTS[key]).__name__
                    row.updated_at = now
                    row.updated_by = str(actor)
                    row.requires_restart = 0
                    row.source = "runtime"
                    row.validation_status = "valid"
                await session.commit()
            self.values.update(checked)
            self.apply()
            await self.audit("runtime_settings_update", actor, before=before, after=checked)
        return await self.get()

    async def reset(self, actor: str):
        return await self.update(dict(DEFAULTS), actor)

    async def get(self):
        return {
            "settings": [
                {"key": key, "value": value, "type": type(DEFAULTS[key]).__name__,
                 "requires_restart": False, "validation_status": "valid"}
                for key, value in self.values.items()
            ],
            "publishing_mode": self.values["publishing_mode"],
            "credential_configured": bool(self.runtime.square_publisher.credential_file),
            "telegram_token_configured": bool(self.runtime.telegram_review.config.token),
            "auto_worker_last_error": self.auto_worker_last_error,
            "auto_worker_last_cycle_at": self.auto_worker_last_cycle_at,
            "auto_worker_failures": self.auto_worker_failures,
            "auto_skip_reasons": dict(self.auto_skip_reasons),
            "auto_last_skip_reason": self.auto_last_skip_reason,
        }

    async def audits(self, limit=100, offset=0):
        async with self.runtime.database.sessions() as session:
            rows = (await session.scalars(select(OperationsAuditRecord)
                .order_by(OperationsAuditRecord.created_at.desc())
                .offset(max(offset, 0)).limit(min(limit, 100)))).all()
        return [{"audit_id": r.audit_id, "action": r.action, "actor": r.actor,
                 "source": r.source, "object_id": r.object_id,
                 "success": bool(r.success), "safe_error_code": r.safe_error_code,
                 "created_at": r.created_at.isoformat()} for r in rows]

    async def run(self):
        while self.runtime.running:
            try:
                if (self.values["publishing_mode"] == "AUTO"
                        and self.values["auto_approval_enabled"]):
                    # Database maintenance or a pathological query must never
                    # freeze AUTO forever. A later cycle can safely retry any
                    # unprocessed accepted draft.
                    await asyncio.wait_for(
                        self._auto_approve(),
                        timeout=AUTO_APPROVAL_CYCLE_TIMEOUT_SECONDS,
                    )
                self.auto_worker_last_error = None
                self.auto_worker_last_cycle_at = datetime.now(UTC).isoformat()
            except asyncio.CancelledError:
                raise
            except (OSError, RuntimeError, SQLAlchemyError) as exc:
                # A transient storage failure must not permanently kill AUTO.
                self.auto_worker_failures += 1
                self.auto_worker_last_error = type(exc).__name__
                logger.exception("auto_approval_cycle_failed")
            await asyncio.sleep(2)

    async def _auto_approve(self):
        # Recover reviews left pending by a restart or a previous rejected gate.
        # A rejected AUTO gate must always be finalized; otherwise five such
        # rows fill the review queue and silently block every newer draft.
        pending = await self.runtime.telegram_review.repository.list(
            status=ReviewStatus.PENDING.value, limit=5
        )
        processed_drafts = set()
        approved = 0
        for item in pending:
            # repository.list already returns the full persisted review payload;
            # fetching each row again adds needless SQLite work to every cycle.
            review = ContentReview(**item)
            processed_drafts.add(review.draft_id)
            event = await self.runtime.content_events.repository.get(review.event_id)
            if event and self._requires_manual_review_in_auto_mode(
                event.get("event_type")
            ):
                continue
            if await self._decide_auto_review(review, event=event):
                approved += 1
            # Drain the review queue incrementally so one slow SQLite cycle
            # cannot cancel work for every pending review and fresh candidate.
            return approved

        # Filter in SQL so newer terminal/approved rows cannot hide accepted work.
        drafts = await self.runtime.content_writer.repository.list(
            30,
            status="accepted",
            generated_after=datetime.now(UTC) - timedelta(
                seconds=self.values["freshness_draft_seconds"]
            ),
        )
        # AUTO only needs a small, high-value pool for the next publishing slot.
        # Process one candidate per cycle; serial queue maintenance for a batch
        # used to outlive the freshness window and repeatedly time out.
        drafts.sort(key=self._auto_priority, reverse=True)
        publishable_drafts = [
            draft
            for draft in drafts
            if not self._requires_manual_review_in_auto_mode(
                draft.get("event_type")
            )
        ]
        drafts = self._diverse_auto_candidates(publishable_drafts, limit=1)
        for draft in drafts:
            if draft["draft_id"] in processed_drafts:
                continue
            try:
                event = await self.runtime.content_events.repository.get(draft["event_id"])
                if not event or event.get("status") != "accepted":
                    continue
                review_data = await self.runtime.telegram_review.queue_draft(
                    draft["draft_id"],
                    maintain_queue=False,
                    draft=draft,
                    event=event,
                    source="system_auto",
                )
                review = ContentReview(**review_data)
                if await self._decide_auto_review(review, draft=draft, event=event):
                    approved += 1
            except (ValueError, KeyError, TypeError) as exc:
                reason = str(exc) or type(exc).__name__
                self.auto_skip_reasons[reason] += 1
                self.auto_last_skip_reason = reason
                continue
        return approved

    async def _decide_auto_review(self, review, draft=None, event=None):
        draft = draft or await self.runtime.content_writer.repository.get(review.draft_id)
        event = event or await self.runtime.content_events.repository.get(review.event_id)
        if not draft or not event:
            review.review_status = ReviewStatus.INVALIDATED
            await self.runtime.telegram_review.repository.decide(
                review, "accepted", 0, 0, ReviewDecision.APPROVE.value,
                "auto_source_missing",
            )
            return False

        if self._requires_manual_review_in_auto_mode(event.get("event_type")):
            self.auto_skip_reasons["manual_review_required"] += 1
            self.auto_last_skip_reason = "manual_review_required"
            return False

        gate = await self.runtime.telegram_review.approval_gate(review, draft, event)
        review.metadata["reviewer_source"] = "system_auto"
        review.review_status = gate.status
        draft_status = (
            "approved_for_publishing" if gate.accepted
            else "review_expired" if gate.status == ReviewStatus.EXPIRED
            else "accepted"
        )
        await self.runtime.telegram_review.repository.decide(
            review, draft_status, 0, 0, ReviewDecision.APPROVE.value,
            None if gate.accepted else gate.message,
        )
        if not gate.accepted:
            reason = f"approval_gate_{gate.status.value}"
            self.auto_skip_reasons[reason] += 1
            self.auto_last_skip_reason = reason
            return False
        await self.audit(
            "auto_approve", "system_auto", "system_auto", review.draft_id
        )
        return True

    @staticmethod
    def _requires_manual_review(event_type):
        return event_type in MANUAL_REVIEW_ONLY_EVENT_TYPES

    def _requires_manual_review_in_auto_mode(self, event_type):
        # Square's explicit AUTO mode may approve only the event types already
        # allowlisted for Square publishing; higher-risk remaining types stay
        # behind the human review queue.
        return self._requires_manual_review(event_type) and (
            getattr(self, "values", {}).get("publishing_mode") != "AUTO"
            or event_type not in SQUARE_GROWTH_EVENT_TYPES
        )

    def _auto_priority(self, draft):
        publisher = self.runtime.square_publisher
        symbol_focus = publisher._symbol_focus(draft["symbol"])
        trend_rank_fn = getattr(publisher, "_trend_rank", None)
        trend_rank = trend_rank_fn(draft["symbol"]) if trend_rank_fn else None
        trend_bonus_fn = getattr(publisher, "_trend_bonus", None)
        trend_bonus = trend_bonus_fn(trend_rank) if trend_bonus_fn else 0
        actionability = ACTIONABILITY_BY_EVENT.get(draft.get("event_type", ""), 50)
        # Blend live trend rank with event actionability. A trending coin should
        # rise only when it also carries a useful event; high-conviction whale,
        # liquidation and setup events still retain the strongest base scores.
        decision_score = (
            actionability
            + min(symbol_focus, 100) * 0.35
            + trend_bonus
        )
        return (
            decision_score,
            -int(trend_rank or 999),
            symbol_focus,
            float(draft.get("quality_score") or 0),
            -float(draft.get("similarity_score") or 1),
            str(draft.get("generated_at") or ""),
        )

    def _diverse_auto_candidates(self, drafts, limit=5):
        """Fill an AUTO batch with different editorial subjects first."""
        ai_only = [d for d in drafts if d.get("editorial_provider") == "pro_analyst_ai"]
        if ai_only:
            drafts = ai_only
        selected = []
        deferred = []
        categories = set()
        for draft in drafts:
            category = CONTENT_CATEGORY_BY_EVENT.get(
                str(draft.get("event_type") or ""), "market_update"
            )
            if category in categories:
                deferred.append(draft)
                continue
            categories.add(category)
            selected.append(draft)
            if len(selected) == limit:
                return selected
        return (selected + deferred)[:limit]
