from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta


def summarize_content_intelligence(published: list[dict], *, weeks: int = 8) -> dict:
    """Summarize only completed posts and manually reported audience metrics."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(weeks=weeks)
    records = [row for row in published if row.get("status") == "published"]
    weekly = {}
    monday = now.date() - timedelta(days=now.weekday())
    for offset in range(weeks - 1, -1, -1):
        start = datetime.combine(monday - timedelta(weeks=offset), time.min, tzinfo=UTC)
        key = start.strftime("%G-W%V")
        weekly[key] = {"week_start": start.date().isoformat(), "published_posts": 0,
                       "posts_with_views": 0, "views": None, "interactions": None}
    posts_with_views = []
    in_window_posts = 0
    topic_data = defaultdict(list)
    seen_hashes: dict[str, str] = {}
    duplicates = []
    for row in records:
        published_at = row.get("published_at") or row.get("created_at")
        if isinstance(published_at, str):
            try:
                published_at = datetime.fromisoformat(published_at)
            except ValueError:
                published_at = None
        if published_at and published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=UTC)
        if not published_at or published_at < cutoff:
            continue
        in_window_posts += 1
        iso = published_at.astimezone(UTC).strftime("%G-W%V")
        bucket = weekly.setdefault(iso, {"week_start": published_at.date().isoformat(),
            "published_posts": 0, "posts_with_views": 0, "views": None, "interactions": None})
        bucket["published_posts"] += 1
        metrics = row.get("analytics") or {}
        if metrics.get("views") is not None:
            bucket["posts_with_views"] += 1
            bucket["views"] = (bucket["views"] or 0) + metrics["views"]
            interactions = sum(metrics.get(k) or 0 for k in ("likes", "comments", "shares"))
            bucket["interactions"] = (bucket["interactions"] or 0) + interactions
            posts_with_views.append(row)
            for key in ("event_type", "post_format", "style", "content_angle"):
                value = row.get(key)
                if value:
                    topic_data[(key, str(value))].append(metrics["views"])
        content_hash = row.get("final_rendered_hash") or row.get("normalized_text_hash")
        if content_hash:
            if content_hash in seen_hashes:
                duplicates.append({"publish_id": row.get("publish_id"),
                                   "similar_to": seen_hashes[content_hash],
                                   "method": "identical_persisted_content_hash"})
            else:
                seen_hashes[content_hash] = row.get("publish_id")
    similar = []
    comparable = records[-80:]
    texts = []
    for row in comparable:
        text = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ",
                      str(row.get("final_rendered_text") or "").casefold()).strip()
        tokens = text.split()
        width = 4
        shingles = ({" ".join(tokens[i:i + width])
                     for i in range(len(tokens) - width + 1)} if len(tokens) >= width else set())
        texts.append((row, len(text), shingles))
    for index, (left, left_length, left_shingles) in enumerate(texts):
        if left_length < 40 or not left_shingles:
            continue
        for right, right_length, right_shingles in texts[index + 1:]:
            if (right_length < 40 or not right_shingles
                    or left.get("publish_id") == right.get("publish_id")):
                continue
            intersection = len(left_shingles & right_shingles)
            score = intersection / len(left_shingles | right_shingles)
            if score >= 0.85:
                similar.append({"publish_id": left.get("publish_id"),
                                "similar_to": right.get("publish_id"),
                                "similarity": round(score, 3),
                                "method": "normalized_four_token_shingle_jaccard"})
    topic_summary = []
    for (dimension, topic), views in topic_data.items():
        topic_summary.append({"dimension": dimension, "topic": topic, "sample_size": len(views),
                              "average_views": round(sum(views) / len(views), 2)})
    topic_summary.sort(key=lambda row: row["average_views"], reverse=True)
    recommendations = []
    by_dimension = defaultdict(list)
    for row in topic_summary:
        if row["sample_size"] >= 3:
            by_dimension[row["dimension"]].append(row)
    for dimension_rows in by_dimension.values():
        baseline = sum(row["average_views"] for row in dimension_rows) / len(dimension_rows)
        for row in dimension_rows:
            if row["average_views"] >= baseline * 1.2:
                recommendations.append({**row,
                    "basis": f"average views are >=20% above {row['dimension']} mean ({baseline:.1f}); sample >=3"})
    return {
        "window_weeks": weeks,
        "published_posts": in_window_posts,
        "posts_with_manual_views": len(posts_with_views),
        "weekly": list(weekly.values()),
        "topic_performance": topic_summary,
        "recommendations": recommendations,
        "duplicate_posts": duplicates,
        "similar_posts": similar,
        "analytics_source": "manually_recorded_platform_metrics_only",
        "limitations": ["No platform metrics are inferred where they were not recorded.",
                        "Topic recommendations require at least three posts with measured views."],
    }


class ContentIntelligenceService:
    def __init__(self, runtime) -> None:
        self.runtime = runtime

    async def report(self, weeks: int = 8) -> dict:
        rows = await self.runtime.square_publisher.list(limit=500)
        return summarize_content_intelligence(rows, weeks=weeks)
