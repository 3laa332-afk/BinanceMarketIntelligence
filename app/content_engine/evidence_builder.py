from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from math import isfinite
from typing import Any

from app.content_engine.config import ContentEngineConfig
from app.content_engine.freshness_gate import FreshnessGate
from app.content_engine.models import EvidenceItem


class EvidenceBuilder:
    def __init__(self, config: ContentEngineConfig) -> None:
        self.config = config
        self.freshness = FreshnessGate(config)

    def build(self, event_id: str, symbol: str, market: str, facts: list[dict[str, Any]], now: datetime | None = None) -> list[EvidenceItem]:
        now = now or datetime.now(UTC)
        result = []
        for index, fact in enumerate(facts):
            source_time = fact.get("source_event_time")
            status, age = self.freshness.evaluate(fact["source_group"], source_time, now)
            value = self.numeric_or_none(fact.get("value"))
            baseline = self.numeric_or_none(fact.get("baseline"))
            normalized = self.numeric_or_none(fact.get("normalized"))
            available = value is not None and fact.get("ready", True)
            relation = fact.get("relation", "supports") if available else "unavailable"
            contribution = float(fact.get("contribution", 0)) if available and status == "fresh" else 0.0
            token = f"{event_id}:{fact['type']}:{index}"
            result.append(EvidenceItem(
                evidence_id=sha256(token.encode()).hexdigest()[:32], event_id=event_id,
                evidence_type=fact["type"], source_module=fact.get("source_module", fact["source_group"]),
                source_group=fact["source_group"], source_market=fact.get("source_market", market), symbol=symbol,
                observed_at=now, source_event_time=source_time, value=value, baseline_value=baseline,
                normalized_value=normalized, unit=fact.get("unit", ""), direction=fact.get("direction", "unknown"),
                contribution_score=contribution, reliability_score=float(fact.get("reliability", 80)) if available else 0,
                freshness_seconds=age, freshness_status=status if available else "unavailable",
                readiness_status="ready" if available else "unavailable", relation=relation,
                explanation_ar=fact.get("explanation", "المصدر غير متاح؛ لم تُخمّن قيمة ولم يحتسب كنقطة سلبية."),
                raw_reference={k: v for k, v in fact.get("reference", {}).items() if k in {"kind", "id", "window", "field", "side", "size_usdt"}},
                calculation_version=self.config.calculation_version,
            ))
        return result

    @staticmethod
    def numeric_or_none(value: Any) -> float | None:
        """Permit finite numeric scalars only; containers never reach numeric models."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        return number if isfinite(number) else None
