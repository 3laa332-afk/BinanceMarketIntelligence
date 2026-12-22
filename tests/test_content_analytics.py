import pytest

from dashboard.content_analytics import summarize_content_performance


def test_summary_compares_published_content_types_without_counting_missing_metrics_as_zero():
    rows = [
        {
            "status": "published",
            "event_type": "LIQUIDATION_BURST",
            "selected_style": "ENGAGING",
            "content_angle": "التصفيات",
            "analytics": {"views": 1000, "likes": 40, "comments": 5, "shares": 5},
        },
        {
            "status": "published",
            "event_type": "LIQUIDATION_BURST",
            "selected_style": "ENGAGING",
            "content_angle": "التصفيات",
            "analytics": {"views": 500, "likes": 10, "comments": None, "shares": 0},
        },
        {
            "status": "published",
            "event_type": "FUNDING_EXTREME",
            "selected_style": "ANALYTICAL",
            "content_angle": "التمويل",
            "analytics": {"views": None, "likes": 99, "comments": 99, "shares": 99},
        },
        {"status": "pending_publish", "event_type": "LIQUIDATION_BURST", "analytics": {"views": 9000}},
        {"status": "published", "event_type": "BREAKOUT_ATTEMPT", "analytics": None},
    ]

    summary = summarize_content_performance(rows, "event_type")

    liquidation = next(row for row in summary if row["event_type"] == "LIQUIDATION_BURST")
    funding = next(row for row in summary if row["event_type"] == "FUNDING_EXTREME")
    assert liquidation["published_posts"] == 2
    assert liquidation["posts_with_views"] == 2
    assert liquidation["average_views"] == 750
    assert liquidation["interaction_posts"] == 2
    assert liquidation["interaction_rate_pct"] == 4.0
    assert funding["published_posts"] == 1
    assert funding["average_views"] is None
    assert funding["interaction_posts"] == 0
    assert funding["interaction_rate_pct"] is None


def test_summary_requires_supported_dimension():
    with pytest.raises(ValueError, match="unsupported_content_performance_dimension"):
        summarize_content_performance([], "headline")

