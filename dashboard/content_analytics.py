from __future__ import annotations

from collections import defaultdict
from typing import Any


def summarize_content_performance(
    rows: list[dict[str, Any]], group_by: str
) -> list[dict[str, Any]]:
    """Aggregate manually collected platform metrics without treating missing values as zero."""
    if group_by not in {"event_type", "selected_style", "content_angle", "post_format"}:
        raise ValueError("unsupported_content_performance_dimension")

    groups: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "published_posts": 0,
            "posts_with_views": 0,
            "views_total": 0,
            "interaction_posts": 0,
            "interactions_total": 0,
            "interaction_views_total": 0,
        }
    )
    for row in rows:
        if row.get("status") != "published":
            continue
        analytics = row.get("analytics") or {}
        # A group with no collected metrics provides no audience comparison.
        if not analytics:
            continue
        key = str(row.get(group_by) or "غير مصنف").strip() or "غير مصنف"
        item = groups[key]
        item["published_posts"] += 1
        views = analytics.get("views")
        if views is not None:
            views = max(0, int(views))
            item["posts_with_views"] += 1
            item["views_total"] += views
        interactions = [analytics.get(name) for name in ("likes", "comments", "shares")]
        if views is not None and views > 0 and any(value is not None for value in interactions):
            item["interaction_posts"] += 1
            item["interaction_views_total"] += views
            item["interactions_total"] += sum(
                max(0, int(value)) for value in interactions if value is not None
            )

    result = []
    for label, values in groups.items():
        result.append(
            {
                group_by: label,
                "published_posts": int(values["published_posts"]),
                "posts_with_views": int(values["posts_with_views"]),
                "average_views": (
                    round(values["views_total"] / values["posts_with_views"], 1)
                    if values["posts_with_views"]
                    else None
                ),
                "interaction_posts": int(values["interaction_posts"]),
                "interaction_rate_pct": (
                    round(
                        100 * values["interactions_total"]
                        / values["interaction_views_total"],
                        2,
                    )
                    if values["interaction_views_total"]
                    else None
                ),
            }
        )
    return sorted(
        result,
        key=lambda row: (
            row["average_views"] is not None,
            row["average_views"] or -1,
            row["published_posts"],
        ),
        reverse=True,
    )
