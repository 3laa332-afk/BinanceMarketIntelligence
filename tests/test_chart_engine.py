from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

from app.chart_engine import (
    ChartIntelligenceService,
    analyze_klines,
    render_png,
)
from app.collectors.rest_client import PublicRestClient
from app.content_engine.config import ContentEngineConfig
from app.content_engine.models import (
    MANUAL_REVIEW_ONLY_EVENT_TYPES,
    SQUARE_GROWTH_EVENT_TYPES,
    EventType,
    qualifies_square_growth_event,
)
from app.content_engine.service import ContentEventService
from app.content_engine.writer.config import ContentWriterConfig
from app.content_engine.writer.service import ContentWriterService
from app.image_studio import ImageStudioService
from app.storage.database import Database


def klines(count: int, *, open_signal: bool = False, last_open: bool = False):
    now = datetime.now(UTC)
    rows = []
    close = 100.0
    pattern = (0.4, 0.2, -0.3, 0.2, 0.4, -0.3)
    for index in range(count):
        if open_signal:
            change = pattern[index % len(pattern)]
            current = close + change
        else:
            current = 100.0
        open_price = close
        high = max(open_price, current) + 0.03
        low = min(open_price, current) - 0.03
        if open_signal and index == count - 2:
            high = current + 0.12
        open_time = int((now - timedelta(hours=count + 1 - index)).timestamp() * 1000)
        close_time = open_time + 3_599_999
        quote_volume = current * 10
        rows.append([
            open_time, str(open_price), str(high), str(low), str(current), "10",
            close_time, str(quote_volume), "10", str(current), "5", "0",
        ])
        close = current
    if open_signal:
        previous_close = float(rows[-1][4])
        prior_high = max(float(row[2]) for row in rows[-21:-1])
        current = prior_high + 0.02
        open_time = int((now - timedelta(hours=1)).timestamp() * 1000)
        rows[-1] = [
            open_time, str(previous_close), str(max(previous_close, current) + .03),
            str(min(previous_close, current) - .03), str(current), "30",
            open_time + 3_599_999, str(current * 30), "30", str(current), "0", "0",
        ]
    if last_open:
        rows[-1][6] = int((now + timedelta(hours=1)).timestamp() * 1000)
    return rows, now


def test_analyze_closed_candles_indicators_and_no_signal():
    rows, now = klines(211, last_open=True)
    report = analyze_klines(
        rows, symbol="BTCUSDT", market_type="spot", interval="1h", fetched_at=now
    )

    assert report["candle_count"] == 210
    assert report["closed_candles_only"] is True
    assert report["signal"]["status"] == "no_signal"
    assert report["indicators"]["ema20"][-1] == pytest.approx(100)
    assert report["indicators"]["ema200"][-1] == pytest.approx(100)
    assert report["indicators"]["rsi14"][-1] == pytest.approx(50)
    assert report["indicators"]["macd"][-1] == pytest.approx(0)


def test_confirmed_signal_requires_confluence_and_derives_risk_levels():
    rows, now = klines(260, open_signal=True)
    report = analyze_klines(
        rows, symbol="BTCUSDT", market_type="futures", interval="1h", fetched_at=now
    )
    signal = report["signal"]

    assert signal["status"] == "confirmed"
    assert signal["direction"] == "bullish"
    assert signal["entry"] == report["last_price"]
    assert signal["stop_loss"] < signal["entry"]
    assert signal["targets"] == sorted(signal["targets"])
    assert len(signal["reasons"]) >= 5
    assert report["trend"] == "bullish"
    assert 0 <= signal["strength"] <= 100
    assert signal["strength_scale"].endswith("not a probability")
    assert len(signal["strength_evidence"]) == 6
    assert report["advanced"]["volume_profile"]["point_of_control"] > 0
    assert report["advanced"]["market_structure"]["direction"] in {
        "bullish", "bearish", "mixed_or_transitioning"
    }
    assert "basis" in report["advanced"]["range_phase"]


def test_rejects_insufficient_or_malformed_kline_data():
    rows, now = klines(209)
    with pytest.raises(ValueError, match="insufficient_closed_klines"):
        analyze_klines(rows, symbol="BTCUSDT", market_type="spot", interval="15m", fetched_at=now)
    rows, now = klines(210)
    rows[4][3] = "101"  # Low cannot exceed the candle's open or close.
    with pytest.raises(ValueError, match="kline_ohlc_invalid"):
        analyze_klines(rows, symbol="BTCUSDT", market_type="spot", interval="15m", fetched_at=now)


def test_stale_closed_candles_are_labeled_and_cannot_confirm_a_signal():
    rows, now = klines(260, open_signal=True)
    for row in rows:
        row[0] -= 3 * 3_600_000
        row[6] -= 3 * 3_600_000

    report = analyze_klines(
        rows, symbol="BTCUSDT", market_type="spot", interval="1h", fetched_at=now
    )

    assert report["data_freshness"]["status"] == "stale"
    assert report["data_freshness"]["age_seconds"] > report["data_freshness"]["maximum_age_seconds"]
    assert report["signal"]["status"] == "no_signal"
    assert report["signal"]["entry"] is None
    assert report["signal"]["targets"] == []


def test_render_png_is_a_decodable_high_resolution_chart():
    rows, now = klines(260, open_signal=True)
    report = analyze_klines(rows, symbol="ETHUSDT", market_type="spot", interval="4h", fetched_at=now)
    image_bytes = render_png(report)
    assert image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    image = Image.open(io.BytesIO(image_bytes))
    assert image.format == "PNG"
    assert image.size == (1600, 1200)


def test_image_studio_creates_a_linked_programmatic_cover_not_ai_claim(tmp_path):
    rows, now = klines(260, open_signal=True)
    report = analyze_klines(rows, symbol="ETHUSDT", market_type="spot", interval="4h", fetched_at=now)
    report["report_id"] = "c" * 64
    chart_png = render_png(report)
    service = ImageStudioService(tmp_path)

    asset = service.create_chart_cover(report, chart_png)
    image = Image.open(io.BytesIO(service.artifact_path(asset["image_id"]).read_bytes()))

    assert asset["chart_report_id"] == report["report_id"]
    assert asset["rendering_type"] == "programmatic_template"
    assert asset["ai_generated"] is False
    assert image.format == "PNG"
    assert image.size == (1600, 900)
    assert service.artifact_path("../secret") is None


@pytest.mark.asyncio
async def test_service_uses_shared_rest_client_and_persists_report_and_png(tmp_path):
    rows, _ = klines(260, open_signal=True)

    class SharedRest:
        calls = 0

        async def klines(self, symbol, market_type, interval, limit, **kwargs):
            self.calls += 1
            assert (symbol, market_type, limit) == ("BTCUSDT", "spot", 500)
            return rows

    rest = SharedRest()
    service = ChartIntelligenceService(rest, artifact_dir=tmp_path)
    report, png = await service.generate("btcusdt", "spot", "1h")
    cached_report, cached_png = await service.generate("BTCUSDT", "spot", "1h")

    assert rest.calls == 3
    assert report["report_id"] == cached_report["report_id"]
    assert png == cached_png
    assert (tmp_path / f"{report['report_id']}.png").read_bytes() == png
    assert service.artifact_path(report["report_id"]).is_file()
    assert service.artifact_path("../secret") is None


@pytest.mark.asyncio
async def test_public_rest_klines_validates_inputs_and_selects_existing_market_endpoint():
    client = object.__new__(PublicRestClient)
    calls = []

    async def fake_get(base, path, params):
        calls.append((base, path, params))
        return []

    client._get = fake_get
    assert await client.klines("BTCUSDT", "futures", "4h") == []
    assert calls == [
        ("https://fapi.binance.com", "/fapi/v1/klines", {
            "symbol": "BTCUSDT", "interval": "4h", "limit": 300,
        })
    ]
    await client.klines("BTCUSDT", "spot", "1h", start_time=1, end_time=2)
    assert calls[-1][2]["startTime"] == 1
    assert calls[-1][2]["endTime"] == 2
    with pytest.raises(ValueError, match="kline_time_range_invalid"):
        await client.klines("BTCUSDT", "spot", "1h", start_time=2, end_time=1)
    with pytest.raises(ValueError, match="interval_invalid"):
        await client.klines("BTCUSDT", "spot", "3m")


@pytest.mark.asyncio
async def test_chart_analysis_creates_reviewable_draft_through_existing_content_pipeline(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'chart_content.db'}")
    await database.initialize()
    runtime = SimpleNamespace(database=database, running=True, latest={}, spot_futures=SimpleNamespace(states={}))
    runtime.content_events = ContentEventService(runtime, ContentEngineConfig())
    runtime.content_writer = ContentWriterService(runtime, ContentWriterConfig())
    runtime.image_studio = ImageStudioService(tmp_path / "images")
    rows, _ = klines(260, open_signal=True)

    class SharedRest:
        async def klines(self, symbol, market_type, interval, limit, **kwargs):
            return rows

    service = ChartIntelligenceService(SharedRest(), tmp_path / "charts")
    report, _ = await service.generate("BTCUSDT", "spot", "1h")
    report["image_studio"] = runtime.image_studio.create_chart_cover(report, render_png(report))
    draft = await service.create_review_draft(runtime, report)
    event = await runtime.content_events.repository.get(draft.event_id)
    saved = await runtime.content_writer.repository.get(draft.draft_id)

    assert saved["status"] == "accepted", (saved.get("rejection_reasons"), saved.get("final_rendered_text"))
    assert saved["event_type"] == "CHART_TECHNICAL_ANALYSIS"
    assert saved["metadata"]["chart_studio"]["report_id"] == report["report_id"]
    assert saved["metadata"]["chart_studio"]["image_studio"]["ai_generated"] is False
    assert event["status"] == "accepted"
    assert event["metadata"]["chart_studio"]["signal_status"] == "confirmed"
    assert saved["final_rendered_text"]
    await database.close()


@pytest.mark.parametrize("direction", ["high_sweep", "low_sweep"])
def test_liquidity_sweep_and_stop_hunt_candidates_are_serializable(direction):
    rows, now = klines(260)
    # Repeated flat pivots form a real two-touch pool in this isolated fixture.
    # Only the final closed candle breaches and reclaims that pool.
    if direction == "high_sweep":
        rows[-1][2] = "101.0"
    else:
        rows[-1][3] = "99.0"
    report = analyze_klines(rows, symbol="BTCUSDT", market_type="spot", interval="1h", fetched_at=now)
    advanced = report["advanced"]
    assert advanced["status"] == "calculated"
    assert advanced["liquidity_sweeps"]
    assert advanced["stop_hunt_candidates"]
    assert advanced["stop_hunt_candidates"][0]["direction"] == direction
    for sweep in advanced["liquidity_sweeps"]:
        assert sweep["direction"] in {"high_sweep", "low_sweep"}
    for candidate in advanced["stop_hunt_candidates"]:
        assert candidate["direction"] in {"high_sweep", "low_sweep"}
        assert isinstance(candidate["price"], float)
    # The report must survive JSON encoding and the PNG renderer.
    json.dumps(report)
    assert render_png(report)[:8] == b"\x89PNG\r\n\x1a\n"


def test_chart_content_is_human_review_only_and_never_auto_growth_eligible():
    metadata = {"chart_studio": {
        "report_id": "a" * 64, "signal_status": "confirmed",
        "closed_candles_only": True, "last_price": 100.0,
        "ema20": 99.0, "rsi14": 60.0,
    }, "confidence_score": 0.9}
    event_type = EventType.CHART_TECHNICAL_ANALYSIS.value
    assert event_type in MANUAL_REVIEW_ONLY_EVENT_TYPES
    # Chart drafts are publisher candidates only through manual review, and
    # only when they pass the confidence gate.
    assert event_type in SQUARE_GROWTH_EVENT_TYPES
    assert qualifies_square_growth_event(event_type, metadata)
    assert not qualifies_square_growth_event(event_type, {**metadata, "confidence_score": 0.2})
    assert not qualifies_square_growth_event(event_type, {"chart_studio": {"report_id": "x"}})


def test_chart_api_returns_analysis_and_downloadable_png(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes import router

    rows, now = klines(260, open_signal=True)
    report = analyze_klines(rows, symbol="BTCUSDT", market_type="spot", interval="1h", fetched_at=now)
    report_id = "b" * 64
    report.update({"report_id": report_id, "image_url": f"/api/charts/artifacts/{report_id}.png"})
    png = render_png(report)
    path = tmp_path / f"{report_id}.png"
    path.write_bytes(png)

    class ChartService:
        async def generate(self, *_args):
            return report, png

        def artifact_path(self, requested):
            return path if requested == report_id else None

        async def create_review_draft(self, *_args):
            return {
                "event_id": "chart-event", "draft_id": "chart-draft",
                "status": "accepted", "quality_score": 92,
            }

    from types import SimpleNamespace
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = SimpleNamespace(
        chart_intelligence=ChartService(),
        image_studio=ImageStudioService(tmp_path / "images"),
    )
    with TestClient(app) as client:
        data = client.get("/api/charts/BTCUSDT?market_type=spot&interval=1h")
        image = client.get(f"/api/charts/artifacts/{report_id}.png")
        cover = client.post("/api/image-studio/chart-covers/BTCUSDT?market_type=spot&interval=1h")
        cover_image = client.get(cover.json()["image_url"])
        draft = client.post("/api/charts/BTCUSDT/draft?market_type=spot&interval=1h")
    assert data.status_code == 200
    assert "candles" not in data.json()
    assert data.json()["signal"]["status"] == "confirmed"
    assert image.status_code == 200 and image.content == png
    assert image.headers["content-type"] == "image/png"
    assert cover.status_code == 200
    assert cover.json()["ai_generated"] is False
    assert cover_image.status_code == 200 and cover_image.headers["content-type"] == "image/png"
    assert draft.status_code == 200
    assert draft.json()["review_required"] is True
    assert draft.json()["published"] is False
    assert draft.json()["cover_image_url"]
