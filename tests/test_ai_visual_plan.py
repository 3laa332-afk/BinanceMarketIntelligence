"""Tests for AI-driven visual plan passed to create_ai_visual."""

import asyncio
from types import SimpleNamespace

from app.image_studio import IMAGE_TYPES, ImageStudioService
from app.square_publisher.service import SquarePublisherService


def _runtime(tmp_path):
    studio = ImageStudioService(tmp_path / "images")
    studio.artifact_dir.mkdir(parents=True, exist_ok=True)

    class FakeChart:
        async def generate(self, symbol, market, interval):
            return {"report_id": "a" * 64, "symbol": symbol}, b"\x89PNG\r\n"

    return SimpleNamespace(image_studio=studio, chart_intelligence=FakeChart()), studio


def test_ai_visual_plan_is_passed_to_create_ai_visual(tmp_path, monkeypatch):
    monkeypatch.setenv("BMI_IMAGE_PROVIDER_URL", "https://example.com/image")
    runtime, studio = _runtime(tmp_path)

    captured = {}

    def fake_create_ai_visual(image_type, prompt, *, report=None, chart_png=None):
        captured["image_type"] = image_type
        captured["prompt"] = prompt
        captured["report"] = report
        captured["chart_png"] = chart_png
        return {"image_id": "a" * 64, "image_url": "/api/x.png"}

    monkeypatch.setattr(studio, "create_ai_visual", fake_create_ai_visual)

    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    draft = SimpleNamespace(symbol="ETHUSDT")
    data = {
        "symbol": "ETHUSDT",
        "market": "spot",
        "metadata": {
            "ai_visual_plan": {
                "image_type": "altcoin_analysis",
                "image_prompt": "Bearish altcoin momentum, glowing red liquidity wall, dark navy studio background",
            }
        },
    }

    path = asyncio.run(service._generate_missing_image(data, draft))

    assert captured["image_type"] == "altcoin_analysis"
    assert "liquidity wall" in captured["prompt"]
    assert captured["report"]["symbol"] == "ETHUSDT"
    assert captured["chart_png"] == b"\x89PNG\r\n"
    assert path == studio.artifact_path("a" * 64)


def test_ai_visual_plan_falls_back_when_absent(tmp_path, monkeypatch):
    monkeypatch.setenv("BMI_IMAGE_PROVIDER_URL", "https://example.com/image")
    runtime, studio = _runtime(tmp_path)

    captured = {}

    def fake_create_ai_visual(image_type, prompt, *, report=None, chart_png=None):
        captured["image_type"] = image_type
        captured["prompt"] = prompt
        return {"image_id": "b" * 64, "image_url": "/api/y.png"}

    monkeypatch.setattr(studio, "create_ai_visual", fake_create_ai_visual)

    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    draft = SimpleNamespace(symbol="BTCUSDT")
    data = {"symbol": "BTCUSDT", "market": "spot", "metadata": {}}

    asyncio.run(service._generate_missing_image(data, draft))

    assert captured["image_type"] == "market_sentiment"
    assert "BTCUSDT" in captured["prompt"]
    assert 3 <= len(captured["prompt"]) <= 500


def test_ai_visual_plan_invalid_type_and_prompt_sanitized(tmp_path, monkeypatch):
    monkeypatch.setenv("BMI_IMAGE_PROVIDER_URL", "https://example.com/image")
    runtime, studio = _runtime(tmp_path)

    captured = {}

    def fake_create_ai_visual(image_type, prompt, *, report=None, chart_png=None):
        captured["image_type"] = image_type
        captured["prompt"] = prompt
        return {"image_id": "c" * 64, "image_url": "/api/z.png"}

    monkeypatch.setattr(studio, "create_ai_visual", fake_create_ai_visual)

    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    draft = SimpleNamespace(symbol="SOLUSDT")
    data = {
        "symbol": "SOLUSDT",
        "market": "spot",
        "metadata": {
            "ai_visual_plan": {
                "image_type": "not_a_real_type",
                "image_prompt": "ab",  # too short -> default
            }
        },
    }

    asyncio.run(service._generate_missing_image(data, draft))

    # Invalid type falls back to market_sentiment (within IMAGE_TYPES).
    assert captured["image_type"] in IMAGE_TYPES
    assert captured["image_type"] == "market_sentiment"
    # Too-short prompt replaced by a valid default.
    assert 3 <= len(captured["prompt"]) <= 500


def test_ai_visual_plan_control_chars_stripped(tmp_path, monkeypatch):
    monkeypatch.setenv("BMI_IMAGE_PROVIDER_URL", "https://example.com/image")
    runtime, studio = _runtime(tmp_path)

    captured = {}

    def fake_create_ai_visual(image_type, prompt, *, report=None, chart_png=None):
        captured["prompt"] = prompt
        return {"image_id": "d" * 64, "image_url": "/api/w.png"}

    monkeypatch.setattr(studio, "create_ai_visual", fake_create_ai_visual)

    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    draft = SimpleNamespace(symbol="XRPUSDT")
    data = {
        "symbol": "XRPUSDT",
        "market": "spot",
        "metadata": {
            "ai_visual_plan": {
                "image_type": "crypto_news_visual",
                "image_prompt": "Bullish\x00 momentum\x1f with\x7f glowing teal waves",
            }
        },
    }

    asyncio.run(service._generate_missing_image(data, draft))

    assert "\x00" not in captured["prompt"]
    assert "\x1f" not in captured["prompt"]
    assert "\x7f" not in captured["prompt"]
    assert "Bullish" in captured["prompt"]