from __future__ import annotations

from datetime import UTC, datetime

from app.content_intelligence import summarize_content_intelligence


def test_recommendations_require_measured_views_and_minimum_sample():
    now = datetime.now(UTC)
    rows = []
    for index, views in enumerate((1000, 1200, 1100, 100, 120, 110)):
        rows.append({
            "publish_id": f"post-{index}", "status": "published", "published_at": now,
            "event_type": "CHART_TECHNICAL_ANALYSIS" if index < 3 else "NEWS",
            "post_format": "analysis", "style": "professional",
            "content_angle": "market-structure" if index < 3 else "news",
            "final_rendered_hash": f"hash-{index}",
            "final_rendered_text": f"distinct content material number {index} with additional long text for similarity check",
            "analytics": {"views": views, "likes": 20, "comments": 5, "shares": 3},
        })
    rows.append({"publish_id": "unmeasured", "status": "published", "published_at": now,
                 "event_type": "UNMEASURED", "analytics": None})
    report = summarize_content_intelligence(rows, weeks=4)

    assert report["published_posts"] == 7
    assert report["posts_with_manual_views"] == 6
    assert report["recommendations"]
    assert all(item["sample_size"] >= 3 and "20% above" in item["basis"]
               for item in report["recommendations"])
    assert all(item["views"] is None or item["views"] >= 0 for item in report["weekly"])
    assert report["analytics_source"] == "manually_recorded_platform_metrics_only"


def test_duplicate_content_uses_persisted_hash_and_detects_similar_text():
    now = datetime.now(UTC)
    repeated = "An identical published market structure post with enough content to be evaluated for repetition."
    rows = [
        {"publish_id": "a", "status": "published", "published_at": now,
         "final_rendered_hash": "same", "final_rendered_text": repeated},
        {"publish_id": "b", "status": "published", "published_at": now,
         "final_rendered_hash": "same", "final_rendered_text": repeated},
    ]
    report = summarize_content_intelligence(rows)
    assert report["duplicate_posts"][0]["method"] == "identical_persisted_content_hash"
    assert report["similar_posts"][0]["similarity"] == 1.0
    assert report["similar_posts"][0]["method"] == "normalized_four_token_shingle_jaccard"


def test_similarity_detection_scales_to_recent_posts_without_character_diffing():
    now = datetime.now(UTC)
    common = "market structure volume confirmation risk context price action and trend analysis " * 35
    rows = [{"publish_id": f"post-{i}", "status": "published", "published_at": now,
             "final_rendered_hash": f"unique-{i}",
             "final_rendered_text": common + f" sample-specific-section-{i}"}
            for i in range(80)]
    report = summarize_content_intelligence(rows)
    assert len(report["similar_posts"]) == 3160
    assert report["similar_posts"][0]["similarity"] > 0.85
