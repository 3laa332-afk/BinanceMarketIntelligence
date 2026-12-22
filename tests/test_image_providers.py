from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.chart_engine import analyze_klines, render_png
from app.image_providers import ImageProviderManager, LocalDiffusersProvider
from app.image_studio import IMAGE_TYPES, ImageStudioService


def klines(count: int):
    now = datetime.now(UTC)
    rows = []
    price = 200.0
    for index in range(count):
        op = price
        price += (0.15 if index % 3 else -0.1)
        start = int((now - timedelta(hours=count + 1 - index)).timestamp() * 1000)
        rows.append([start, str(op), str(max(op, price) + .2), str(min(op, price) - .2),
                     str(price), "10", start + 3_599_999, str(price * 10), "10", str(price), "5", "0"])
    return rows, now


class AvailableProvider:
    name = "test_provider"

    def status(self):
        return {"name": self.name, "available": True}

    def generate(self, prompt: str, *, width: int, height: int) -> bytes:
        assert "no prices" in prompt
        output = io.BytesIO()
        Image.new("RGB", (width, height), "#263b50").save(output, "PNG")
        return output.getvalue()


def test_local_ai_provider_checks_installed_resources_without_downloading():
    status = LocalDiffusersProvider(model_path="Z:/missing-local-model").status()
    assert status["available"] is False
    assert status["network_downloads"] is False
    assert set(IMAGE_TYPES) == {
        "bitcoin_market_analysis", "altcoin_analysis", "crypto_news_visual",
        "educational_infographic", "article_cover", "market_sentiment", "trading_concept",
    }


def test_ai_visual_layers_real_market_facts_after_artwork(tmp_path):
    rows, now = klines(260)
    report = analyze_klines(rows, symbol="BTCUSDT", market_type="spot", interval="1h", fetched_at=now)
    report["report_id"] = "a" * 64
    chart = render_png(report)
    studio = ImageStudioService(tmp_path, ImageProviderManager([AvailableProvider()]))

    asset = studio.create_ai_visual(
        "bitcoin_market_analysis", "Abstract Bitcoin geometry", report=report, chart_png=chart
    )
    image_path = studio.artifact_path(asset["image_id"])

    assert asset["ai_generated"] is True
    assert asset["rendering_type"] == "ai_artwork_with_programmatic_overlay"
    assert asset["market_data_source"] == "Binance public klines"
    assert asset["market_data_time"] == report["latest_candle_time"]
    assert image_path and Image.open(image_path).size == (1600, 900)


def test_ai_visual_refuses_fake_or_unavailable_provider(tmp_path):
    studio = ImageStudioService(tmp_path, ImageProviderManager([]))
    with pytest.raises(RuntimeError, match="image_provider_unavailable"):
        studio.create_ai_visual("trading_concept", "Abstract chart concept")
    with pytest.raises(ValueError, match="image_type_invalid"):
        studio.create_ai_visual("invented_type", "Abstract chart concept")


def test_image_studio_api_generates_and_downloads_a_provider_backed_visual(tmp_path):
    from types import SimpleNamespace

    from app.api.routes import router

    studio = ImageStudioService(tmp_path, ImageProviderManager([AvailableProvider()]))
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = SimpleNamespace(image_studio=studio)

    with TestClient(app) as client:
        capabilities = client.get("/api/image-studio/providers")
        created = client.post("/api/image-studio/generate", json={
            "image_type": "trading_concept", "prompt": "Abstract candle shapes",
        })
        downloaded = client.get(created.json()["image_url"])

    assert capabilities.json()["available"] == ["test_provider"]
    assert created.status_code == 200
    assert created.json()["ai_generated"] is True
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "image/png"
