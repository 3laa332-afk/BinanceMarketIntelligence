from dataclasses import dataclass

from app.content_engine.models import DEFAULT_SQUARE_EXCLUDED_STABLECOINS


@dataclass(frozen=True)
class ContentWriterConfig:
    enabled: bool = True
    provider: str = "deterministic"
    default_language: str = "ar"
    default_length: str = "MEDIUM"
    generate_style_variants: bool = True
    maximum_variants_per_event: int = 3
    minimum_event_score: float = 70
    minimum_confidence_score: float = 65
    maximum_event_age_seconds: int = 180
    reject_if_source_became_stale: bool = True
    maximum_drafts_per_scan: int = 10
    scan_interval_seconds: float = 120
    minimum_quality_score: float = 78
    writer_version: str = "3.2.0"
    editorial_enabled: bool = True
    editorial_version: str = "3.8.0"
    maximum_full_text_similarity: float = 0.68
    trade_scenarios_enabled: bool = True
    excluded_stablecoins: frozenset[str] = DEFAULT_SQUARE_EXCLUDED_STABLECOINS
