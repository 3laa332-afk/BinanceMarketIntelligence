from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    delete,
    insert,
    select,
    text,
)
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.models.intelligence import INTELLIGENCE_CALCULATION_VERSION

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class Record(Base):
    __tablename__ = "market_records"
    __table_args__ = (
        Index("ix_market_records_kind_time", "kind", "event_time"),
        Index("ix_market_records_symbol_time", "symbol", "event_time"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    market_type: Mapped[str] = mapped_column(String(12))
    symbol: Mapped[str] = mapped_column(String(24))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class AlertRecord(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(160))
    symbol: Mapped[str] = mapped_column(String(24))
    severity: Mapped[str] = mapped_column(String(12))
    confidence: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class LiquidityRecord(Base):
    __tablename__ = "liquidity_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    market_type: Mapped[str] = mapped_column(String(12))
    symbol: Mapped[str] = mapped_column(String(24))
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    wall_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class Phase23Record(Base):
    __tablename__ = "phase23_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(40))
    market_type: Mapped[str] = mapped_column(String(12))
    symbol: Mapped[str] = mapped_column(String(24))
    severity: Mapped[str | None] = mapped_column(String(24), nullable=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class SpotFuturesPairRecord(Base):
    __tablename__ = "spot_futures_pairs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(24))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class BasisSnapshotRecord(Base):
    __tablename__ = "basis_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(24))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class LeadLagSnapshotRecord(Base):
    __tablename__ = "lead_lag_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(24))
    window_seconds: Mapped[int] = mapped_column(Integer)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class CrossMarketStateRecord(Base):
    __tablename__ = "cross_market_states"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(24))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class IntelligenceReportRecord(Base):
    __tablename__ = "intelligence_reports"
    __table_args__ = (
        Index("ix_intelligence_report_symbol_time", "symbol", "generated_at"),
        Index("ix_intelligence_report_fingerprint", "snapshot_fingerprint"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    snapshot_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    market_type: Mapped[str] = mapped_column(String(12), index=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    calculation_version: Mapped[str] = mapped_column(String(24))
    payload: Mapped[str] = mapped_column(Text)


class IntelligenceEvidenceRecord(Base):
    __tablename__ = "intelligence_evidence"
    __table_args__ = (
        Index("ix_intelligence_evidence_report", "report_id", "evidence_id"),
        Index("ix_intelligence_evidence_symbol_time", "symbol", "observed_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[str] = mapped_column(String(64), index=True)
    evidence_id: Mapped[str] = mapped_column(String(160), index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    market_type: Mapped[str] = mapped_column(String(12), index=True)
    category: Mapped[str] = mapped_column(String(32), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    raw_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class IntelligenceScoreBreakdownRecord(Base):
    __tablename__ = "intelligence_score_breakdowns"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[str] = mapped_column(String(64), index=True)
    score_key: Mapped[str] = mapped_column(String(40), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentEventRecord(Base):
    __tablename__ = "content_events"
    __table_args__ = (
        Index("ix_content_events_filter", "symbol", "event_type", "status", "detected_at"),
        Index("ix_content_events_score", "event_score", "detected_at"),
        Index("ix_content_events_writer_queue", "status", "event_score", "detected_at"),
        Index("ix_content_events_status_detected", "status", "detected_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    market: Mapped[str] = mapped_column(String(16), index=True)
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    direction: Mapped[str] = mapped_column(String(12), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    event_score: Mapped[float] = mapped_column(Float, index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    calculation_version: Mapped[str] = mapped_column(String(32))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentEventEvidenceRecord(Base):
    __tablename__ = "content_event_evidence"
    __table_args__ = (Index("ix_content_evidence_event_relation", "event_id", "relation"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event_id: Mapped[str] = mapped_column(String(64))
    source_group: Mapped[str] = mapped_column(String(32))
    relation: Mapped[str] = mapped_column(String(16))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    calculation_version: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)


class ContentEventScoreBreakdownRecord(Base):
    __tablename__ = "content_event_score_breakdown"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    score_key: Mapped[str] = mapped_column(String(48))
    value: Mapped[float] = mapped_column(Float)
    payload: Mapped[str] = mapped_column(Text)


class ContentEventConflictRecord(Base):
    __tablename__ = "content_event_conflicts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    evidence_id: Mapped[str] = mapped_column(String(64))
    penalty: Mapped[float] = mapped_column(Float)
    payload: Mapped[str] = mapped_column(Text)


class ContentDraftRecord(Base):
    __tablename__ = "content_drafts"
    __table_args__ = (
        Index("ix_content_drafts_event_status", "event_id", "status", "generated_at"),
        # AUTO asks for the newest rows of one status on every cycle. The old
        # index began with event_id, so SQLite still sorted/scanned drafts and
        # could block the API long enough for the dashboard to show false
        # REVIEW/stopped fallback values.
        Index("ix_content_drafts_status_generated", "status", "generated_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    selected_style: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    preferred: Mapped[int] = mapped_column(Integer, default=0, index=True)
    writer_version: Mapped[str] = mapped_column(String(24))
    calculation_version: Mapped[str] = mapped_column(String(32))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentDraftFactRecord(Base):
    __tablename__ = "content_draft_facts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fact_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    draft_id: Mapped[str] = mapped_column(String(64), index=True)
    event_id: Mapped[str] = mapped_column(String(64))
    evidence_id: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)


class ContentDraftQualityRecord(Base):
    __tablename__ = "content_draft_quality_breakdown"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentDraftViolationRecord(Base):
    __tablename__ = "content_draft_violations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), index=True)
    violation: Mapped[str] = mapped_column(String(160), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ContentPhraseHistoryRecord(Base):
    __tablename__ = "content_phrase_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    phrase_type: Mapped[str] = mapped_column(String(20), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    text_value: Mapped[str] = mapped_column(Text)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ContentReviewRecord(Base):
    __tablename__ = "content_reviews"
    __table_args__ = (
        Index("ix_content_reviews_status_created", "status", "created_at"),
        Index(
            "ix_content_reviews_status_expiry_queue",
            "status",
            "expires_at",
            "review_id",
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    short_id: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    draft_id: Mapped[str] = mapped_column(String(64), index=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    callback_nonce: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentReviewActionRecord(Base):
    __tablename__ = "content_review_actions"
    __table_args__ = (Index("ix_review_actions_review_created", "review_id", "created_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    review_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(32), index=True)
    user_id: Mapped[str] = mapped_column(String(32))
    chat_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentReviewNotificationRecord(Base):
    __tablename__ = "content_review_notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_id: Mapped[str] = mapped_column(String(64), index=True)
    chat_id: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ContentReviewStateRecord(Base):
    __tablename__ = "content_review_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    state_value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ContentReviewFailureRecord(Base):
    __tablename__ = "content_review_failures"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reason: Mapped[str] = mapped_column(String(64), index=True)
    user_id_masked: Mapped[str] = mapped_column(String(32))
    chat_id_masked: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ContentPublishRecord(Base):
    __tablename__ = "content_publish_records"
    __table_args__ = (
        Index("ix_publish_status_created", "status", "created_at"),
        Index("ix_content_publish_safe_error_created", "safe_error", "created_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publish_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    draft_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    platform_post_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    safe_error: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentPublishAnalyticsRecord(Base):
    """Latest manually recorded audience metrics for a published post."""
    __tablename__ = "content_publish_analytics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publish_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NewsArticleRecord(Base):
    """Durable, source-attributed news intelligence item and measured reactions."""
    __tablename__ = "news_articles"
    __table_args__ = (
        Index("ix_news_articles_published", "published_at"),
        Index("ix_news_articles_source_published", "source", "published_at"),
    )
    item_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(80), index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[str] = mapped_column(Text)


class ResearchArticleRecord(Base):
    __tablename__ = "research_articles"
    __table_args__ = (Index("ix_research_articles_type_created", "research_type", "created_at"),)
    article_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    research_type: Mapped[str] = mapped_column(String(40), index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class ContentPublishAttemptRecord(Base):
    __tablename__ = "content_publish_attempts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publish_id: Mapped[str] = mapped_column(String(64), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), index=True)
    safe_error: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class RuntimeSettingRecord(Base):
    __tablename__ = "runtime_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    value: Mapped[str] = mapped_column(Text)
    value_type: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_by: Mapped[str] = mapped_column(String(64))
    requires_restart: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(24), default="runtime")
    validation_status: Mapped[str] = mapped_column(String(24), default="valid")


class OperationsAuditRecord(Base):
    __tablename__ = "operations_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(24), index=True)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    success: Mapped[int] = mapped_column(Integer, default=1, index=True)
    safe_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class DraftEditorAuditRecord(Base):
    __tablename__ = "draft_editor_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    draft_id: Mapped[str] = mapped_column(String(64), index=True)
    draft_version: Mapped[str] = mapped_column(String(64), index=True)
    final_rendered_hash: Mapped[str] = mapped_column(String(64), index=True)
    accepted: Mapped[int] = mapped_column(Integer, default=0, index=True)
    safe_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[str] = mapped_column(Text)


class _ObservedWriteLock(asyncio.Lock):
    def __init__(self) -> None:
        super().__init__()
        self.owner: str | None = None
        self.acquired_at: float | None = None
        self.slow_waits = 0
        self.last_wait_ms = 0.0
        self.last_waiter: str | None = None
        self.last_wait_owner: str | None = None
        self.last_holder: str | None = None
        self.last_hold_ms = 0.0
        self.owner_operation: str | None = None
        self.slow_holds = 0
        self.last_slow_operation: str | None = None
        self.last_slow_hold_ms = 0.0

    @staticmethod
    def _caller_operation() -> str | None:
        frame = inspect.currentframe()
        try:
            frame = frame.f_back if frame else None
            while frame:
                filename = frame.f_code.co_filename.replace("\\", "/")
                if (
                    frame.f_code.co_name not in {"acquire", "__aenter__"}
                    and not filename.endswith("/asyncio/locks.py")
                ):
                    return (
                        f"{Path(filename).name}:"
                        f"{frame.f_code.co_name}:{frame.f_lineno}"
                    )
                frame = frame.f_back
        finally:
            del frame
        return None

    async def acquire(self) -> bool:
        started = time.perf_counter()
        owner_at_wait = self.owner
        task = asyncio.current_task()
        waiter = task.get_name() if task else None
        operation = self._caller_operation()
        acquired = await super().acquire()
        waited_ms = (time.perf_counter() - started) * 1000
        if waited_ms >= 100:
            self.slow_waits += 1
            self.last_wait_ms = round(waited_ms, 2)
            self.last_waiter = waiter
            self.last_wait_owner = owner_at_wait
        self.owner = waiter
        self.acquired_at = time.perf_counter()
        self.owner_operation = operation
        return acquired

    def release(self) -> None:
        slow_log = None
        if self.acquired_at is not None:
            self.last_holder = self.owner
            self.last_hold_ms = round(
                (time.perf_counter() - self.acquired_at) * 1000, 2
            )
            if self.last_hold_ms >= 500:
                self.slow_holds += 1
                self.last_slow_operation = self.owner_operation
                self.last_slow_hold_ms = self.last_hold_ms
                slow_log = {
                    "lock_owner": self.owner,
                    "lock_operation": self.owner_operation,
                    "lock_hold_ms": self.last_hold_ms,
                }
        self.owner = None
        self.acquired_at = None
        self.owner_operation = None
        super().release()
        if slow_log:
            logger.warning("database_write_lock_slow", extra=slow_log)

    def health(self) -> dict[str, Any]:
        held_ms = (
            round((time.perf_counter() - self.acquired_at) * 1000, 2)
            if self.acquired_at is not None
            else 0.0
        )
        return {
            "database_write_lock_locked": self.locked(),
            "database_write_lock_owner": self.owner,
            "database_write_lock_held_ms": held_ms,
            "database_write_lock_slow_waits": self.slow_waits,
            "database_write_lock_last_wait_ms": self.last_wait_ms,
            "database_write_lock_last_waiter": self.last_waiter,
            "database_write_lock_last_wait_owner": self.last_wait_owner,
            "database_write_lock_last_holder": self.last_holder,
            "database_write_lock_last_hold_ms": self.last_hold_ms,
            "database_write_lock_owner_operation": self.owner_operation,
            "database_write_lock_slow_holds": self.slow_holds,
            "database_write_lock_last_slow_operation": self.last_slow_operation,
            "database_write_lock_last_slow_hold_ms": self.last_slow_hold_ms,
        }


class Database:
    def __init__(self, url: str) -> None:
        self.path: Path | None = None
        if url.startswith("sqlite"):
            db_path = url.rsplit("///", 1)[-1]
            if not db_path.startswith(":memory:"):
                self.path = Path(db_path).resolve()
                self.path.parent.mkdir(parents=True, exist_ok=True)
        engine_options = {"connect_args": {"timeout": 15}} if url.startswith("sqlite") else {}
        self.engine = create_async_engine(url, **engine_options)
        if url.startswith("sqlite"):
            sqlalchemy_event.listen(
                self.engine.sync_engine, "connect", self._configure_sqlite_connection
            )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self._write_lock = _ObservedWriteLock()
        self.slow_statement_count = 0
        self.last_slow_statement: str | None = None
        self.last_slow_statement_ms = 0.0
        if url.startswith("sqlite"):
            sqlalchemy_event.listen(
                self.engine.sync_engine,
                "before_cursor_execute",
                self._before_cursor_execute,
            )
            sqlalchemy_event.listen(
                self.engine.sync_engine,
                "after_cursor_execute",
                self._after_cursor_execute,
            )
        self.errors = 0
        self._liquidity_coalesce_pending: dict[tuple[str, str], float] = {}

    @staticmethod
    def _before_cursor_execute(
        connection, _cursor, _statement, _parameters, _context, _executemany
    ) -> None:
        connection.info.setdefault("_bmi_statement_start_times", []).append(
            time.perf_counter()
        )

    def _after_cursor_execute(
        self, connection, _cursor, statement, _parameters, _context, executemany
    ) -> None:
        starts = connection.info.get("_bmi_statement_start_times", [])
        if not starts:
            return
        elapsed_ms = (time.perf_counter() - starts.pop()) * 1000
        if elapsed_ms < 500:
            return
        normalized = " ".join(statement.split())[:300]
        self.slow_statement_count += 1
        self.last_slow_statement = normalized
        self.last_slow_statement_ms = round(elapsed_ms, 2)
        logger.warning(
            "database_statement_slow",
            extra={
                "database_statement": normalized,
                "database_statement_ms": self.last_slow_statement_ms,
                "database_statement_executemany": executemany,
                "database_write_lock_owner": self._write_lock.owner,
                "database_write_lock_operation": self._write_lock.owner_operation,
            },
        )

    @staticmethod
    def _configure_sqlite_connection(connection, _record) -> None:
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA temp_store=MEMORY")
            cursor.execute("PRAGMA cache_size=-64000")
            cursor.execute("PRAGMA busy_timeout=15000")
            cursor.execute("PRAGMA wal_autocheckpoint=2000")
        finally:
            cursor.close()

    def storage_health(self, warning_gb: float = 100.0) -> dict[str, Any]:
        """Constant-time filesystem metadata check; never scans database tables."""
        size = self.path.stat().st_size if self.path and self.path.exists() else 0
        size_gb = size / (1024**3)
        return {
            "database_size_bytes": size,
            "database_size_gb": round(size_gb, 2),
            "database_size_warning": size_gb >= warning_gb,
            "database_size_warning_threshold_gb": warning_gb,
            "database_slow_statement_count": self.slow_statement_count,
            "database_last_slow_statement": self.last_slow_statement,
            "database_last_slow_statement_ms": self.last_slow_statement_ms,
        } | self._write_lock.health()

    async def initialize(self) -> None:
        async with self.engine.begin() as conn:
            if self.engine.url.get_backend_name() == "sqlite":
                await conn.execute(text("PRAGMA journal_mode=WAL"))
                await conn.execute(text("PRAGMA synchronous=NORMAL"))
                await conn.execute(text("PRAGMA temp_store=MEMORY"))
                await conn.execute(text("PRAGMA cache_size=-64000"))
                await conn.execute(text("PRAGMA busy_timeout=15000"))
            await conn.run_sync(Base.metadata.create_all)
            # Keep hot-query indexes and retire redundant write-heavy indexes
            # on deployed files; create_all does not alter existing indexes.
            if self.engine.url.get_backend_name() == "sqlite":
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_content_drafts_status_generated "
                    "ON content_drafts (status, generated_at)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_content_events_status_detected "
                    "ON content_events (status, detected_at)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_content_publish_status_published "
                    "ON content_publish_records (status, published_at)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_content_publish_safe_error_created "
                    "ON content_publish_records (safe_error, created_at)"
                ))
                for index_name, payload_key in (
                    ("ix_content_publish_hash_final", "final_rendered_hash"),
                    ("ix_content_publish_hash_normalized", "normalized_text_hash"),
                    ("ix_content_publish_hash_fingerprint", "event_fingerprint"),
                    ("ix_content_publish_hash_material", "material_fingerprint"),
                ):
                    await conn.execute(text(
                        f"CREATE INDEX IF NOT EXISTS {index_name} "
                        "ON content_publish_records "
                        f"(json_extract(payload, '$.{payload_key}')) "
                        "WHERE status = 'published'"
                    ))
                await conn.execute(text(
                    "DROP INDEX IF EXISTS ix_content_reviews_expiry_queue"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_content_reviews_status_expiry_queue "
                    "ON content_reviews (status, expires_at, review_id)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_market_records_kind_time "
                    "ON market_records (kind, event_time)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_market_records_symbol_time "
                    "ON market_records (symbol, event_time)"
                ))
                for index in (
                    "ix_alerts_key",
                    "ix_alerts_symbol",
                    "ix_market_records_kind",
                    "ix_market_records_market_type",
                    "ix_market_records_symbol",
                    "ix_liquidity_records_kind",
                    "ix_liquidity_records_market_type",
                    "ix_liquidity_records_symbol",
                    "ix_liquidity_records_status",
                    "ix_liquidity_records_wall_id",
                    "ix_phase23_records_event_id",
                    "ix_phase23_records_kind",
                    "ix_phase23_records_market_type",
                    "ix_phase23_records_symbol",
                    "ix_phase23_records_severity",
                    "ix_phase23_symbol_market_time",
                    "ix_phase23_kind_severity_time",
                    "ix_spot_futures_pairs_symbol",
                    "ix_basis_snapshots_symbol",
                    "ix_basis_symbol_time",
                    "ix_lead_lag_snapshots_symbol",
                    "ix_lead_lag_snapshots_window_seconds",
                    "ix_lead_lag_symbol_window_time",
                    "ix_cross_market_states_symbol",
                    "ix_cross_market_states_status",
                    "ix_cross_market_symbol_time",
                    "ix_content_event_evidence_event_id",
                    "ix_content_event_evidence_source_group",
                    "ix_content_event_evidence_relation",
                    "ix_content_draft_facts_event_id",
                    "ix_content_draft_facts_evidence_id",
                    "ix_content_event_score_breakdown_score_key",
                    "ix_content_event_conflicts_evidence_id",
                ):
                    await conn.execute(text(f"DROP INDEX IF EXISTS {index}"))

    async def close(self) -> None:
        await self.engine.dispose()

    async def save(
        self,
        kind: str,
        market_type: str,
        symbol: str,
        event_time: datetime,
        payload: dict[str, Any],
        value: float | None = None,
    ) -> None:
        try:
            serialized_payload = json.dumps(payload, ensure_ascii=False, default=str)
            async with self._write_lock, self.sessions() as session:
                session.add(
                    Record(
                        kind=kind,
                        market_type=market_type,
                        symbol=symbol,
                        event_time=event_time,
                        value=value,
                        payload=serialized_payload,
                    )
                )
                await session.commit()
        except Exception:
            self.errors += 1
            raise

    async def save_many(self, records: list[dict[str, Any]]) -> None:
        if not records:
            return
        phase23_kinds = {
            "large_trade",
            "trade_cluster",
            "possible_absorption",
            "liquidation",
            "liquidation_aggregate",
            "open_interest",
            "funding_snapshot",
            "derivatives_state",
        }
        rows_by_model: list[tuple[type, list[dict[str, Any]]]] = [
            (Record, []),
            (Phase23Record, []),
            (SpotFuturesPairRecord, []),
            (CrossMarketStateRecord, []),
            (BasisSnapshotRecord, []),
            (LeadLagSnapshotRecord, []),
        ]
        record_rows, phase23_rows, pair_rows, cross_market_rows, basis_rows, lead_lag_rows = (
            rows for _, rows in rows_by_model
        )
        for item in records:
            serialized_payload = json.dumps(
                item["payload"], ensure_ascii=False, default=str
            )
            record_rows.append({
                "kind": item["kind"],
                "market_type": item["market_type"],
                "symbol": item["symbol"],
                "event_time": item["event_time"],
                "value": item.get("value"),
                "payload": serialized_payload,
            })
            if item["kind"] in phase23_kinds:
                phase23_rows.append(
                    {
                        "event_id": item["payload"].get("event_id")
                        or item["payload"].get("liquidation_id")
                        or item["payload"].get("cluster_id"),
                        "kind": item["kind"],
                        "market_type": item["market_type"],
                        "symbol": item["symbol"],
                        "severity": item["payload"].get("severity")
                        or item["payload"].get("classification"),
                        "event_time": item["event_time"],
                        "value": item.get("value"),
                        "payload": serialized_payload,
                    }
                )
            if item["kind"] == "spot_futures_pair":
                pair_rows.append(
                    {
                        "symbol": item["symbol"],
                        "event_time": item["event_time"],
                        "payload": serialized_payload,
                    }
                )
            if item["kind"] == "cross_market_state":
                payload = item["payload"]
                cross_market_rows.append(
                    {
                        "symbol": item["symbol"],
                        "event_time": item["event_time"],
                        "status": payload.get("state"),
                        "payload": serialized_payload,
                    }
                )
                basis = payload.get("basis", {})
                basis_rows.append(
                    {
                        "symbol": item["symbol"],
                        "event_time": item["event_time"],
                        "value": basis.get("basis_pct"),
                        "payload": json.dumps(basis, ensure_ascii=False, default=str),
                    }
                )
                lead_lag = payload.get("lead_lag", {})
                lead_lag_rows.append(
                    {
                        "symbol": item["symbol"],
                        "window_seconds": int(lead_lag.get("window_seconds", 60)),
                        "event_time": item["event_time"],
                        "value": lead_lag.get("evidence_score"),
                        "payload": json.dumps(lead_lag, ensure_ascii=False, default=str),
                    }
                )
        try:
            async with self._write_lock, self.sessions() as session:
                for model, rows in rows_by_model:
                    if rows:
                        await session.execute(insert(model), rows)
                await session.commit()
        except Exception:
            self.errors += 1
            raise

    async def save_liquidity_many(self, records: list[dict[str, Any]]) -> None:
        if not records:
            return
        rows = [
            {
                "kind": item["kind"],
                "market_type": item["market_type"],
                "symbol": item["symbol"],
                "status": item.get("status"),
                "wall_id": item.get("wall_id"),
                "event_time": item["event_time"],
                "payload": json.dumps(
                    item["payload"], ensure_ascii=False, default=str
                ),
            }
            for item in records
        ]
        try:
            async with self._write_lock, self.sessions() as session:
                await session.execute(insert(LiquidityRecord), rows)
                await session.commit()
                # Yield after commit so other coroutines can acquire the lock.
                await asyncio.sleep(0)
        except Exception:
            self.errors += 1
            raise

    async def save_intelligence_report(self, report: dict[str, Any]) -> bool:
        """Persist one requested report; return False when its snapshot already exists."""
        try:
            generated_at = _datetime(report["generated_at"])
            report_row = IntelligenceReportRecord(
                report_id=report["report_id"],
                snapshot_fingerprint=report["snapshot_fingerprint"],
                symbol=report["symbol"],
                market_type=report["requested_market"],
                generated_at=generated_at,
                calculation_version=report["calculation_version"],
                payload=json.dumps(report, ensure_ascii=False, default=str),
            )
            evidence = (
                report["supporting_evidence"]
                + report["contradicting_evidence"]
                + report["neutral_evidence"]
                + report["missing_evidence"]
            )
            evidence_rows = [
                IntelligenceEvidenceRecord(
                    report_id=report["report_id"],
                    evidence_id=item["evidence_id"],
                    symbol=report["symbol"],
                    market_type=item["market_type"],
                    category=item["category"],
                    observed_at=_datetime(item["observed_at"]),
                    raw_value=item.get("raw_value"),
                    payload=json.dumps(item, ensure_ascii=False, default=str),
                )
                for item in evidence
            ]
            score_rows = [
                IntelligenceScoreBreakdownRecord(
                    report_id=report["report_id"],
                    score_key=score["key"],
                    value=score.get("value"),
                    payload=json.dumps(score, ensure_ascii=False, default=str),
                )
                for score in report["scores"]
            ]
            async with self._write_lock, self.sessions() as session:
                existing = await session.scalar(
                    select(IntelligenceReportRecord.id).where(
                        IntelligenceReportRecord.symbol == report["symbol"],
                        IntelligenceReportRecord.market_type == report["requested_market"],
                        IntelligenceReportRecord.snapshot_fingerprint
                        == report["snapshot_fingerprint"],
                        IntelligenceReportRecord.calculation_version
                        == report["calculation_version"],
                    )
                )
                if existing is not None:
                    return False
                session.add(report_row)
                session.add_all(evidence_rows + score_rows)
                await session.commit()
                return True
        except Exception:
            self.errors += 1
            raise

    async def intelligence_history(
        self, symbol: str, market_type: str, limit: int, offset: int
    ) -> tuple[int, list[dict[str, Any]]]:
        async with self.sessions() as session:
            filters = [IntelligenceReportRecord.symbol == symbol.upper()]
            if market_type != "combined":
                filters.append(IntelligenceReportRecord.market_type == market_type)
            rows = (
                await session.scalars(
                    select(IntelligenceReportRecord)
                    .where(*filters)
                    .order_by(IntelligenceReportRecord.generated_at.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            count = len(
                (
                    await session.scalars(
                        select(IntelligenceReportRecord.id).where(*filters)
                    )
                ).all()
            )
            items = []
            for row in rows:
                payload = json.loads(row.payload)
                payload["report_source"] = "history"
                payload["version_status"] = (
                    "current"
                    if row.calculation_version == INTELLIGENCE_CALCULATION_VERSION
                    else "legacy"
                )
                items.append(payload)
            return count, items

    async def latest(
        self, kind: str | None = None, symbol: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        async with self.sessions() as session:
            query = select(Record)
            if kind:
                query = query.where(Record.kind == kind)
            if symbol:
                query = query.where(Record.symbol == symbol.upper())
            query = query.order_by(Record.event_time.desc()).limit(min(limit, 1000))
            records = (await session.scalars(query)).all()
            return [
                {
                    "id": row.id,
                    "kind": row.kind,
                    "market_type": row.market_type,
                    "symbol": row.symbol,
                    "event_time": row.event_time,
                    "value": row.value,
                    **json.loads(row.payload),
                }
                for row in records
            ]

    async def save_alert(self, key: str, payload: dict[str, Any]) -> None:
        serialized_payload = json.dumps(payload, ensure_ascii=False, default=str)
        created_at = datetime.now(UTC)
        async with self._write_lock, self.sessions() as session:
            session.add(
                AlertRecord(
                    key=key,
                    symbol=payload["symbol"],
                    severity=payload["severity"],
                    confidence=payload["confidence"],
                    created_at=created_at,
                    payload=serialized_payload,
                )
            )
            await session.commit()

    async def alert_history(
        self, limit: int = 100
    ) -> list[tuple[datetime, dict[str, Any]]]:
        async with self.sessions() as session:
            rows = (
                await session.scalars(
                    select(AlertRecord).order_by(AlertRecord.created_at.desc()).limit(limit)
                )
            ).all()
            return [
                (
                    row.created_at.replace(tzinfo=UTC)
                    if row.created_at.tzinfo is None
                    else row.created_at,
                    json.loads(row.payload),
                )
                for row in rows
            ]

    async def alerts(self, limit: int = 100) -> list[dict[str, Any]]:
        return [payload for _, payload in await self.alert_history(limit)]

    async def apply_retention(
        self, days: int, raw_hours: int = 1, batch_size: int = 500
    ) -> int:
        """Bound each deletion transaction and keep draft/review/publish audits."""
        raw_cutoff = datetime.now(UTC) - timedelta(hours=raw_hours)
        history_cutoff = datetime.now(UTC) - timedelta(days=days)
        raw_models = (
            Record,
            LiquidityRecord,
            Phase23Record,
            SpotFuturesPairRecord,
            BasisSnapshotRecord,
            LeadLagSnapshotRecord,
            CrossMarketStateRecord,
        )
        cleanup = [
            *(
                (model, model.event_time < raw_cutoff, model.event_time)
                for model in raw_models
            ),
            (AlertRecord, AlertRecord.created_at < history_cutoff, AlertRecord.created_at),
            (
                ContentEventEvidenceRecord,
                ContentEventEvidenceRecord.observed_at < history_cutoff,
                ContentEventEvidenceRecord.observed_at,
            ),
            (
                ContentEventScoreBreakdownRecord,
                ContentEventScoreBreakdownRecord.event_id.in_(
                    select(ContentEventRecord.event_id).where(
                        ContentEventRecord.detected_at < history_cutoff
                    )
                ),
                ContentEventScoreBreakdownRecord.id,
            ),
            (
                ContentEventConflictRecord,
                ContentEventConflictRecord.event_id.in_(
                    select(ContentEventRecord.event_id).where(
                        ContentEventRecord.detected_at < history_cutoff
                    )
                ),
                ContentEventConflictRecord.id,
            ),
        ]
        deleted = 0
        for model, predicate, order_column in cleanup:
            async with self._write_lock, self.sessions() as session:
                ids = (
                    select(model.id)
                    .where(predicate)
                    .order_by(order_column)
                    .limit(max(1, min(batch_size, 5_000)))
                )
                result = await session.execute(delete(model).where(model.id.in_(ids)))
                deleted += result.rowcount or 0
                await session.commit()
            await asyncio.sleep(0)
        async with self._write_lock, self.sessions() as session:
            await session.execute(
                delete(IntelligenceReportRecord).where(
                    IntelligenceReportRecord.generated_at < history_cutoff
                )
            )
            await session.commit()
        return deleted


def _datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)
