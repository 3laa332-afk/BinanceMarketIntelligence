from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.chart_engine import analyze_klines
from app.research_writer import AIResearchWriter
from app.storage.database import Database


def make_report():
    now = datetime.now(UTC)
    rows = []
    price = 100.0
    for i in range(260):
        open_price = price
        price += 0.1 if i % 2 else -0.04
        open_time = int((now - timedelta(hours=261 - i)).timestamp() * 1000)
        rows.append([open_time, str(open_price), str(max(open_price, price) + .1),
                     str(min(open_price, price) - .1), str(price), "10",
                     open_time + 3_599_999, str(price * 10), "10", str(price), "5", "0"])
    report = analyze_klines(rows, symbol="BTCUSDT", market_type="spot", interval="4h", fetched_at=now)
    report.update({"report_id": "b" * 64, "image_url": "/api/charts/artifacts/" + "b" * 64 + ".png",
                   "multi_timeframe": {"primary_interval": "4h", "higher_timeframes": [
                       {"interval": "1d", "trend": "mixed"}, {"interval": "1w", "trend": "mixed"}],
                       "aligned_count": 0}})
    return report


@pytest.mark.asyncio
async def test_research_writer_persists_evidence_report_and_deduplicates(tmp_path):
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'research.sqlite'}")
    await db.initialize()
    report = make_report()

    class Charts:
        calls = 0
        async def generate(self, symbol, market, interval):
            self.calls += 1
            return report, b"chart-png"

    class Images:
        def create_chart_cover(self, current_report, png):
            assert current_report["report_id"] == report["report_id"]
            return {"image_id": "cover", "image_url": "/api/image-studio/cover.png",
                    "ai_generated": False}

    runtime = SimpleNamespace(database=db, chart_intelligence=Charts(), image_studio=Images(),
                              news_intelligence=SimpleNamespace(items=[]))
    writer = AIResearchWriter(runtime)

    article = await writer.generate("daily_technical", symbol="BTCUSDT")
    restored = await writer.get(article["article_id"])
    repeated = await writer.generate("daily_technical", symbol="BTCUSDT")

    assert article["thesis"]
    assert {"Evidence", "Conditional scenarios", "Risks and limitations", "Conclusion"}.issubset(
        {section["heading"] for section in article["sections"]}
    )
    assert article["reports"][0]["report_id"] == report["report_id"]
    assert article["writer_type"] == "deterministic_evidence_synthesis"
    assert article["ai_text_generation"] is False
    assert restored["article_id"] == repeated["article_id"] == article["article_id"]
    assert len(await writer.list()) == 1
    await db.close()
