from app.api.routes import _enrich_publish_items


class DraftRepositoryStub:
    async def get(self, draft_id):
        assert draft_id == "draft-latest"
        return {
            "selected_style": "STORYTELLING",
            "content_angle": "تغير الجهة التي تقود الحركة",
            "editorial_version": "3.5.0",
            "selected_evidence_ids": ["e1", "e2", "e3", "e4"],
        }

    async def facts(self, draft_id):
        assert draft_id == "draft-latest"
        return [{"fact_id": f"f{index}"} for index in range(1, 5)]


async def test_latest_published_view_uses_linked_draft_and_facts():
    rows = [
        {
            "draft_id": "draft-latest",
            "status": "published",
            "content_angle": None,
            "style": None,
            "editorial_version": None,
            "selected_evidence_ids": [],
            "facts": [],
        }
    ]

    result = await _enrich_publish_items(rows, DraftRepositoryStub())
    latest = result[0]

    assert latest["content_angle"] == "تغير الجهة التي تقود الحركة"
    assert latest["selected_style"] == "STORYTELLING"
    assert latest["editorial_version"] == "3.5.0"
    assert len(latest["selected_evidence_ids"]) == 4
    assert len(latest["facts"]) == 4
