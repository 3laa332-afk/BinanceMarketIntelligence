from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

log = logging.getLogger(__name__)


@dataclass
class MetricsSnapshot:
    """Snapshot of analytics metrics at a point in time."""
    timestamp: str
    total_generations: int
    accepted_generations: int
    rejected_generations: int
    fallback_count: int
    regeneration_count: int
    avg_quality_score: float
    avg_factual_score: float
    avg_completeness_score: float
    avg_readability_score: float
    avg_engagement_score: float
    avg_style_fit_score: float
    avg_originality_score: float
    avg_compliance_score: float
    avg_uncertainty_score: float
    by_provider: dict[str, dict[str, float]]
    by_event_type: dict[str, dict[str, float]]
    by_symbol: dict[str, dict[str, float]]
    error_counts: dict[str, int]
    latency_p50_ms: float
    latency_p95_ms: float


@dataclass
class GenerationMetrics:
    """Metrics for a single generation event."""
    timestamp: str
    symbol: str
    event_type: str
    provider: str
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
    error: str | None = None


class AnalyticsCollector:
    """
    Collects and aggregates analytics for content generation.
    Provides real-time metrics and periodic snapshots.
    """

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or os.getenv(
            "ANALYTICS_DB_PATH",
            str(Path(__file__).parent.parent.parent / "data" / "analytics.db")
        )
        self._lock = threading.RLock()
        self._buffer: list[GenerationMetrics] = []
        self._buffer_size = 100
        self._init_db()

    def _init_db(self) -> None:
        """Initialize the SQLite database with required tables."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS generation_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    provider TEXT NOT NULL,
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
                    error TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_metrics_timestamp
                ON generation_metrics(timestamp)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_metrics_symbol
                ON generation_metrics(symbol)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_metrics_provider
                ON generation_metrics(provider)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_metrics_event_type
                ON generation_metrics(event_type)
            """)
            conn.commit()

    def record(self, metrics: GenerationMetrics) -> None:
        """Record a generation metrics event (buffered)."""
        with self._lock:
            self._buffer.append(metrics)
            if len(self._buffer) >= self._buffer_size:
                self._flush()

    def _flush(self) -> None:
        """Flush buffered metrics to database."""
        if not self._buffer:
            return
        with sqlite3.connect(self.db_path) as conn:
            for m in self._buffer:
                conn.execute("""
                    INSERT INTO generation_metrics (
                        timestamp, symbol, event_type, provider,
                        quality_score, factual_score, completeness_score,
                        readability_score, engagement_score, style_fit_score,
                        originality_score, compliance_score,
                        uncertainty_handling_score,
                        accepted, fallback_used, regeneration_count,
                        latency_ms, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    m.timestamp, m.symbol, m.event_type, m.provider,
                    m.quality_score, m.factual_score, m.completeness_score,
                    m.readability_score, m.engagement_score, m.style_fit_score,
                    m.originality_score, m.compliance_score,
                    m.uncertainty_handling_score,
                    int(m.accepted), int(m.fallback_used), m.regeneration_count,
                    m.latency_ms, m.error
                ))
            conn.commit()
        self._buffer.clear()

    def force_flush(self) -> None:
        """Force flush any buffered metrics."""
        with self._lock:
            self._flush()

    def get_snapshot(self, since_hours: int = 24) -> MetricsSnapshot:
        """Get aggregated metrics snapshot for the last N hours."""
        since = datetime.now(UTC).timestamp() - (since_hours * 3600)
        since_str = datetime.fromtimestamp(since, UTC).isoformat()

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row

            # Overall stats
            overall = conn.execute("""
                SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN accepted = 1 THEN 1 ELSE 0 END) as accepted,
                    SUM(CASE WHEN accepted = 0 THEN 1 ELSE 0 END) as rejected,
                    SUM(CASE WHEN fallback_used = 1 THEN 1 ELSE 0 END) as fallback,
                    SUM(regeneration_count) as regenerations,
                    AVG(quality_score) as avg_quality,
                    AVG(factual_score) as avg_factual,
                    AVG(completeness_score) as avg_completeness,
                    AVG(readability_score) as avg_readability,
                    AVG(engagement_score) as avg_engagement,
                    AVG(style_fit_score) as avg_style_fit,
                    AVG(originality_score) as avg_originality,
                    AVG(compliance_score) as avg_compliance,
                    AVG(uncertainty_handling_score) as avg_uncertainty
                FROM generation_metrics
                WHERE timestamp >= ?
            """, (since_str,)).fetchone()

            # By provider
            provider_rows = conn.execute("""
                SELECT
                    provider,
                    COUNT(*) as total,
                    SUM(CASE WHEN accepted = 1 THEN 1 ELSE 0 END) as accepted,
                    AVG(quality_score) as avg_quality,
                    AVG(latency_ms) as avg_latency
                FROM generation_metrics
                WHERE timestamp >= ?
                GROUP BY provider
            """, (since_str,)).fetchall()

            # By event type
            event_rows = conn.execute("""
                SELECT
                    event_type,
                    COUNT(*) as total,
                    SUM(CASE WHEN accepted = 1 THEN 1 ELSE 0 END) as accepted,
                    AVG(quality_score) as avg_quality
                FROM generation_metrics
                WHERE timestamp >= ?
                GROUP BY event_type
            """, (since_str,)).fetchall()

            # By symbol
            symbol_rows = conn.execute("""
                SELECT
                    symbol,
                    COUNT(*) as total,
                    SUM(CASE WHEN accepted = 1 THEN 1 ELSE 0 END) as accepted,
                    AVG(quality_score) as avg_quality
                FROM generation_metrics
                WHERE timestamp >= ?
                GROUP BY symbol
            """, (since_str,)).fetchall()

            # Error counts
            error_rows = conn.execute("""
                SELECT error, COUNT(*) as count
                FROM generation_metrics
                WHERE timestamp >= ? AND error IS NOT NULL
                GROUP BY error
            """, (since_str,)).fetchall()

            # Latency percentiles (approximate via SQL)
            latency_rows = conn.execute("""
                SELECT latency_ms FROM generation_metrics
                WHERE timestamp >= ? AND latency_ms IS NOT NULL
                ORDER BY latency_ms
            """, (since_str,)).fetchall()

        latencies = [row["latency_ms"] for row in latency_rows]
        p50 = latencies[len(latencies) // 2] if latencies else 0
        p95 = latencies[int(len(latencies) * 0.95)] if latencies else 0

        return MetricsSnapshot(
            timestamp=datetime.now(UTC).isoformat(),
            total_generations=overall["total"] or 0,
            accepted_generations=overall["accepted"] or 0,
            rejected_generations=overall["rejected"] or 0,
            fallback_count=overall["fallback"] or 0,
            regeneration_count=overall["regenerations"] or 0,
            avg_quality_score=overall["avg_quality"] or 0.0,
            avg_factual_score=overall["avg_factual"] or 0.0,
            avg_completeness_score=overall["avg_completeness"] or 0.0,
            avg_readability_score=overall["avg_readability"] or 0.0,
            avg_engagement_score=overall["avg_engagement"] or 0.0,
            avg_style_fit_score=overall["avg_style_fit"] or 0.0,
            avg_originality_score=overall["avg_originality"] or 0.0,
            avg_compliance_score=overall["avg_compliance"] or 0.0,
            avg_uncertainty_score=overall["avg_uncertainty"] or 0.0,
            by_provider={
                row["provider"]: {
                    "total": row["total"],
                    "accepted": row["accepted"],
                    "acceptance_rate": row["accepted"] / row["total"] if row["total"] > 0 else 0,
                    "avg_quality": row["avg_quality"] or 0.0,
                    "avg_latency_ms": row["avg_latency"] or 0.0,
                }
                for row in provider_rows
            },
            by_event_type={
                row["event_type"]: {
                    "total": row["total"],
                    "accepted": row["accepted"],
                    "acceptance_rate": row["accepted"] / row["total"] if row["total"] > 0 else 0,
                    "avg_quality": row["avg_quality"] or 0.0,
                }
                for row in event_rows
            },
            by_symbol={
                row["symbol"]: {
                    "total": row["total"],
                    "accepted": row["accepted"],
                    "acceptance_rate": row["accepted"] / row["total"] if row["total"] > 0 else 0,
                    "avg_quality": row["avg_quality"] or 0.0,
                }
                for row in symbol_rows
            },
            error_counts={row["error"]: row["count"] for row in error_rows},
            latency_p50_ms=p50,
            latency_p95_ms=p95,
        )

    def export_snapshot_json(self, output_path: str, since_hours: int = 24) -> None:
        """Export snapshot to JSON file."""
        snapshot = self.get_snapshot(since_hours)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(asdataclass(snapshot), f, ensure_ascii=False, indent=2)

    def get_recent_errors(self, limit: int = 50) -> list[dict[str, Any]]:
        """Get recent error records for debugging."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT timestamp, symbol, event_type, provider, error, latency_ms
                FROM generation_metrics
                WHERE error IS NOT NULL
                ORDER BY timestamp DESC
                LIMIT ?
            """, (limit,)).fetchall()
        return [dict(row) for row in rows]


# Back-compat alias
Analytics = AnalyticsCollector