from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.news_intelligence import (
    NewsIntelligenceService,
    analyze_headline,
)

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item><title>Bitcoin ETF approval lifts BTC outlook</title><link>https://news.example.com/1</link>
    <description>Bitcoin drew inflows after approval.</description><pubDate>Thu, 04 Dec 2026 10:00:00 GMT</pubDate></item>
  <item><title>Bitcoin ETF approval lifts BTC outlook</title><link>https://news.example.com/2</link>
    <description>Follow up</description><pubDate>Thu, 04 Dec 2026 10:05:00 GMT</pubDate></item>
  <item><title>Bank discusses crypto markets</title><link>https://news.example.com/3</link>
    <description>No direct market event stated.</description></item>
</channel></rss>"""


def test_news_analysis_preserves_source_time_and_limits_claims():
    item = analyze_headline(
        "Bitcoin ETF approval lifts BTC outlook",
        "Bitcoin drew inflows after approval.",
        "https://news.example.com/story",
        "2026-12-04T10:00:00+00:00",
    )

    assert item["mentioned_assets"] == ["BTC"]
    assert item["sentiment"] == "positive"
    assert item["sentiment_confidence"] == "low"
    assert item["potential_impact"] == "potentially_high"
    assert item["published_at"] == "2026-12-04T10:00:00+00:00"
    assert item["event_time"] is None
    assert item["event_type"] == "regulatory"
    assert 0 <= item["classification_confidence"] <= 1
    assert item["importance"] == "high"
    assert item["market_reaction"]["price_change_pct"] is None


def test_feed_parser_deduplicates_titles_and_does_not_mislabel_bank_as_ban():
    parsed = NewsIntelligenceService.parse_feed(RSS)
    deduplicated = NewsIntelligenceService._deduplicate(parsed)

    assert len(deduplicated) == 3
    assert deduplicated[0]["duplicate_status"] == "unique"
    assert deduplicated[1]["duplicate_status"] == "duplicate"
    assert deduplicated[2]["sentiment"] == "unclear"
    assert deduplicated[2]["potential_impact"] == "unclassified"
    assert all(item["source"] == "CoinDesk" for item in deduplicated)
    with pytest.raises(ValueError, match="doctype_not_allowed"):
        NewsIntelligenceService.parse_feed(b"<!DOCTYPE x [<!ENTITY e 'boom'>]><rss/>")


@pytest.mark.asyncio
async def test_refresh_uses_configured_source_and_returns_attributed_items():
    class Response:
        content = RSS

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self):
            self.requested_urls = []

        async def get(self, url, headers):
            self.requested_urls.append(url)
            assert headers["User-Agent"].startswith("BMI-NewsIntelligence/")
            return Response()

    client = Client()
    service = NewsIntelligenceService(client=client)
    snapshot = await service.refresh()

    assert set(client.requested_urls) == set(snapshot["sources"].values())
    assert snapshot["item_count"] == 9
    assert snapshot["last_refresh_at"]
    assert snapshot["items"][0]["url"] == "https://news.example.com/1"


@pytest.mark.asyncio
async def test_news_is_durable_and_restores_measured_reaction(tmp_path):
    from app.storage.database import Database

    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'news.sqlite'}")
    await db.initialize()

    class Response:
        content = RSS
        def raise_for_status(self):
            return None

    class Client:
        async def get(self, url, headers):
            return Response()

    service = NewsIntelligenceService(client=Client(), database=db)
    await service.refresh()
    item_id = next(x["item_id"] for x in service.items if x["source"] == "CoinDesk")
    article = next(x for x in service.items if x["item_id"] == item_id)
    article["market_reaction"] = {"status": "measured_association_only"}
    await service._persist([article])

    restarted = NewsIntelligenceService(client=Client(), database=db)
    await restarted.initialize()
    assert len(restarted.items) == 9
    persisted = next(x for x in restarted.items if x["item_id"] == item_id)
    assert persisted["market_reaction"]["status"] == "measured_association_only"
    await db.close()


@pytest.mark.asyncio
async def test_news_persistence_waits_for_shared_database_writer_lock(tmp_path):
    from app.storage.database import Database

    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'news-lock.sqlite'}")
    await db.initialize()
    service = NewsIntelligenceService(database=db)
    item = analyze_headline(
        "Bitcoin ETF decision", "A regulator published a decision.",
        "https://news.example.com/decision", "2026-12-04T10:00:00+00:00",
    )

    async with db._write_lock:
        write = asyncio.create_task(service._persist([item]))
        await asyncio.sleep(0)
        assert not write.done()
    await write

    await service.initialize()
    assert any(saved["item_id"] == item["item_id"] for saved in service.items)
    await service.close()
    await db.close()


@pytest.mark.asyncio
async def test_reaction_measures_asset_and_btc_proxy_without_causality_claim():
    published = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=48)
    rows = []
    for index in range(80):
        start = int((published - timedelta(hours=4) + timedelta(hours=index)).timestamp() * 1000)
        close = 100 * (1.002 ** index)
        rows.append([start, str(close / 1.002), str(close * 1.004), str(close * .998),
                     str(close), "2", start + 3_599_999, str(close * 2), "2", str(close), "1", "0"])

    class Rest:
        async def klines(self, symbol, market_type, interval, limit, **kwargs):
            assert interval == "1h" and kwargs["start_time"] < kwargs["end_time"]
            return rows

    item = analyze_headline("Solana protocol upgrade", "Upgrade released", "https://news.example/sol", published.isoformat(), "CoinDesk")
    service = NewsIntelligenceService(client=type("Client", (), {"aclose": lambda self: None})(), rest_client=Rest())
    service.items = [item]
    reaction = await service.reaction(item["item_id"])

    sol = reaction["assets"]["SOL"]
    assert reaction["status"] == "measured_association_only"
    assert sol["time_basis"].startswith("RSS published_at used as proxy")
    assert sol["windows"]["24h"]["return_pct"] is not None
    assert sol["windows"]["24h"]["realized_hourly_volatility_pct"] is not None
    assert sol["benchmark"]["symbol"] == "BTCUSDT"
    assert sol["benchmark"]["windows"]["24h"]["relative_return_vs_btc_pct_points"] is not None
    assert reaction["causality_claim"] is False


def test_news_api_exposes_cached_snapshot_and_explicit_refresh():
    app = FastAPI()
    app.include_router(router)

    class News:
        def snapshot(self):
            return {"source": "CoinDesk", "items": [], "item_count": 0}

        async def refresh(self):
            return {"source": "CoinDesk", "items": [{"item_id": "1"}], "item_count": 1}

    app.state.runtime = type("Runtime", (), {"news_intelligence": News()})()
    with TestClient(app) as client:
        snapshot = client.get("/api/news")
        refreshed = client.post("/api/news/refresh")

    assert snapshot.json()["item_count"] == 0
    assert refreshed.json()["item_count"] == 1
