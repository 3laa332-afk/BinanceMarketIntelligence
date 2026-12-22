from app.content_engine.models import EventConflict, EvidenceItem


class ConflictDetector:
    def detect(self, evidence: list[EvidenceItem], expected_direction: str) -> list[EventConflict]:
        conflicts = []
        for item in evidence:
            if item.relation == "unavailable" or item.freshness_status != "fresh":
                continue
            opposite = {"bullish": "bearish", "bearish": "bullish"}.get(expected_direction)
            if item.relation == "contradicts" or (opposite and item.direction == opposite):
                conflicts.append(EventConflict(evidence_id=item.evidence_id, reason=item.explanation_ar, penalty=min(20, item.reliability_score * 0.2)))
        return conflicts
