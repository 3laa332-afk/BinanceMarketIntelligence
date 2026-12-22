from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class GenerationRecord:
    """Record of a single content generation attempt."""
    record_id: str
    timestamp: str
    symbol: str
    event_type: str
    provider: str
    model: str
    quality_score: float
    factual_score: float
    completeness_score: float
    readability_score: float
    engagement_score: float
    style_fit_score: float
    originality_score: float
    compliance_score: float
    uncertainty_handling_score: float
    accepted: bool
    fallback_used: bool
    regeneration_count: int
    latency_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class ProviderStats:
    """Aggregated stats per provider."""
    provider: str
    total_attempts: int
    accepted: int
    rejected: int
    fallback_count: int
    avg_quality: float
    avg_latency_ms: float
    last_used: str | None
    error_rate: float


class LearningMemory:
    """
    Persistent learning memory for content generation.
    Tracks generation outcomes, provider performance, and enables adaptive behavior.
    """

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or os.getenv(
            "LEARNING_DB_PATH",
            str(Path(__file__).parent.parent.parent / "data" / "learning.db")
        )
        self._lock = threading.RLock()
        self._init_db()

    def _init_db(self) -> None:
        """Initialize the SQLite database with required tables."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS generation_records (
                    record_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    quality_score REAL NOT NULL,
                    factual_score REAL NOT NULL,
                    completeness_score REAL NOT NULL,
                    readability_score REAL NOT NULL,
                    engagement_score REAL NOT NULL,
                    style_fit_score REAL NOT NULL,
                    originality_score REAL NOT NULL,
                    compliance_score REAL NOT NULL,
                    uncertainty_handling_score REAL NOT NULL,
                    accepted INTEGER NOT NULL,
                    fallback_used INTEGER NOT NULL,
                    regeneration_count INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    error TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_generation_timestamp
                ON generation_records(timestamp)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_generation_symbol
                ON generation_records(symbol)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_generation_provider
                ON generation_records(provider)
            """)
            conn.commit()

    def record_generation(self, record: GenerationRecord) -> None:
        """Record a generation attempt outcome."""
        with self._lock:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("""
                    INSERT INTO generation_records (
                        record_id, timestamp, symbol, event_type, provider, model,
                        quality_score, factual_score, completeness_score, readability_score,
                        engagement_score, style_fit_score, originality_score,
                        compliance_score, uncertainty_handling_score,
                        accepted, fallback_used, regeneration_count, latency_ms,
                        prompt_tokens, completion_tokens, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    record.record_id, record.timestamp, record.symbol, record.event_type,
                    record.provider, record.model,
                    record.quality_score, record.factual_score, record.completeness_score,
                    record.readability_score, record.engagement_score, record.style_fit_score,
                    record.originality_score, record.compliance_score,
                    record.uncertainty_handling_score,
                    int(record.accepted), int(record.fallback_used),
                    record.regeneration_count, record.latency_ms,
                    record.prompt_tokens, record.completion_tokens, record.error
                ))
                conn.commit()

    def get_provider_stats(self, since_hours: int = 168) -> list[ProviderStats]:
        """Get aggregated stats per provider for the last N hours (default 7 days)."""
        since = datetime.now(UTC).timestamp() - (since_hours * 3600)
        since_str = datetime.fromtimestamp(since, UTC).isoformat()

        with self._lock:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("""
                    SELECT
                        provider,
                        COUNT(*) as total_attempts,
                        SUM(CASE WHEN accepted = 1 THEN 1 ELSE 0 END) as accepted,
                        SUM(CASE WHEN accepted = 0 THEN 1 ELSE 0 END) as rejected,
                        SUM(CASE WHEN fallback_used = 1 THEN 1 ELSE 0 END) as fallback_count,
                        AVG(quality_score) as avg_quality,
                        AVG(latency_ms) as avg_latency_ms,
                        MAX(timestamp) as last_used,
                        SUM(CASE WHEN error IS NOT NULL THEN 1 ELSE 0 END) * 1.0 / COUNT(*) as error_rate
                    FROM generation_records
                    WHERE timestamp >= ?
                    GROUP BY provider
                """, (since_str,)).fetchall()

        return [
            ProviderStats(
                provider=row["provider"],
                total_attempts=row["total_attempts"],
                accepted=row["accepted"],
                rejected=row["rejected"],
                fallback_count=row["fallback_count"],
                avg_quality=row["avg_quality"] or 0.0,
                avg_latency_ms=row["avg_latency_ms"] or 0.0,
                last_used=row["last_used"],
                error_rate=row["error_rate"] or 0.0,
            )
            for row in rows
        ]

    def get_recent_generations(
        self,
        symbol: str | None = None,
        event_type: str | None = None,
        limit: int = 50
    ) -> list[GenerationRecord]:
        """Get recent generation records, optionally filtered."""
        with self._lock:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                query = "SELECT * FROM generation_records WHERE 1=1"
                params: list[Any] = []
                if symbol:
                    query += " AND symbol = ?"
                    params.append(symbol)
                if event_type:
                    query += " AND event_type = ?"
                    params.append(event_type)
                query += " ORDER BY timestamp DESC LIMIT ?"
                params.append(limit)
                rows = conn.execute(query, params).fetchall()

        return [
            GenerationRecord(
                record_id=row["record_id"],
                timestamp=row["timestamp"],
                symbol=row["symbol"],
                event_type=row["event_type"],
                provider=row["provider"],
                model=row["model"],
                quality_score=row["quality_score"],
                factual_score=row["factual_score"],
                completeness_score=row["completeness_score"],
                readability_score=row["readability_score"],
                engagement_score=row["engagement_score"],
                style_fit_score=row["style_fit_score"],
                originality_score=row["originality_score"],
                compliance_score=row["compliance_score"],
                uncertainty_handling_score=row["uncertainty_handling_score"],
                accepted=bool(row["accepted"]),
                fallback_used=bool(row["fallback_used"]),
                regeneration_count=row["regeneration_count"],
                latency_ms=row["latency_ms"],
                prompt_tokens=row["prompt_tokens"],
                completion_tokens=row["completion_tokens"],
                error=row["error"],
            )
            for row in rows
        ]

    def get_best_provider(self, since_hours: int = 168) -> str | None:
        """Get the best performing provider based on quality and acceptance rate."""
        stats = self.get_provider_stats(since_hours)
        if not stats:
            return None

        # Score providers: quality * acceptance_rate / (1 + error_rate)
        best = max(
            stats,
            key=lambda s: (
                s.avg_quality
                * (s.accepted / max(s.total_attempts, 1))
                / (1 + s.error_rate)
            ) if s.total_attempts > 0 else 0
        )
        return best.provider if best.total_attempts > 5 else None

    def should_use_fallback(self, provider: str, since_hours: int = 24) -> bool:
        """Determine if we should proactively use fallback for a provider."""
        stats = self.get_provider_stats(since_hours)
        for s in stats:
            if s.provider == provider:
                # If error rate > 20% or acceptance < 50%, suggest fallback
                if s.error_rate > 0.2 or (s.total_attempts > 10 and s.accepted / s.total_attempts < 0.5):
                    return True
        return False

    def export_json(self, output_path: str, since_hours: int = 168) -> None:
        """Export recent records to JSON for analysis."""
        records = self.get_recent_generations(limit=1000)
        since = datetime.now(UTC).timestamp() - (since_hours * 3600)
        filtered = [r for r in records if datetime.fromisoformat(r.timestamp.replace("Z", "+00:00")).timestamp() >= since]

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump([asdict(r) for r in filtered], f, ensure_ascii=False, indent=2)