from app.content_engine.config import ContentEngineConfig
from app.content_engine.models import EventConflict, EvidenceItem, ScoreComponent


class EventScorer:
    def __init__(self, config: ContentEngineConfig) -> None:
        self.config = config

    def score(self, evidence: list[EvidenceItem], conflicts: list[EventConflict], completeness: float) -> tuple[float, float, list[ScoreComponent]]:
        supporting = [e for e in evidence if e.relation in {"supports", "partial"} and e.freshness_status == "fresh"]
        # Same-group metrics may add detail, but cannot multiply independent confidence.
        best_by_group: dict[str, EvidenceItem] = {}
        for item in supporting:
            if item.source_group not in best_by_group or item.contribution_score > best_by_group[item.source_group].contribution_score:
                best_by_group[item.source_group] = item
        contributions = min(100.0, sum(e.contribution_score for e in best_by_group.values()))
        conflict_penalty = sum(c.penalty for c in conflicts)
        coverage_penalty = max(0.0, (self.config.minimum_data_completeness - completeness) * 0.5)
        event_score = max(0.0, min(100.0, contributions - conflict_penalty - coverage_penalty))
        if best_by_group:
            quality = sum(e.reliability_score for e in best_by_group.values()) / len(best_by_group)
            freshness = 100.0 * sum(e.freshness_status == "fresh" for e in best_by_group.values()) / len(best_by_group)
        else:
            quality = freshness = 0.0
        independence = min(100.0, len(best_by_group) / max(1, self.config.minimum_independent_sources) * 100)
        confidence = max(0.0, min(100.0, quality * .3 + freshness * .2 + independence * .25 + completeness * .25 - conflict_penalty))
        breakdown = [
            ScoreComponent(key="evidence_contributions", value=contributions, reason="أفضل مساهمة من كل مجموعة مصدر مستقلة"),
            ScoreComponent(key="conflict_penalty", value=-conflict_penalty, reason="خصم الأدلة المتعارضة"),
            ScoreComponent(key="coverage_penalty", value=-coverage_penalty, reason="خصم نقص التغطية المطلوبة"),
            ScoreComponent(key="confidence", value=confidence, reason="جودة وحداثة واستقلال واكتمال المصادر"),
        ]
        return round(event_score, 2), round(confidence, 2), breakdown
