"""Regression tests for officially supported Square image posts."""

import asyncio
from types import SimpleNamespace

from app.image_studio import ImageStudioService
from app.square_publisher.service import SquarePublisherService


def _runtime_with_studio(tmp_path):
    studio = ImageStudioService(tmp_path / "images")
    studio.artifact_dir.mkdir(parents=True, exist_ok=True)
    image_id = "a" * 64
    (studio.artifact_dir / f"{image_id}.png").write_bytes(b"\x89PNG\r\n")
    return SimpleNamespace(image_studio=studio), image_id


def test_capabilities_flag_image_posts():
    service = SquarePublisherService(SimpleNamespace(running=False), enabled=False)
    health = service.health()
    assert health["image_posts_enabled"] is False
    assert health["publishing_capabilities"]["text_post"] is True
    assert health["publishing_capabilities"]["image_post"] is False
    assert "official_flow" in health["publishing_capabilities"]


def test_image_posts_enabled_is_opt_in():
    service = SquarePublisherService(
        SimpleNamespace(running=False), enabled=False, image_posts_enabled=True
    )
    assert service.health()["publishing_capabilities"]["image_post"] is True


def test_resolve_image_path_prefers_generated_cover(tmp_path):
    runtime, image_id = _runtime_with_studio(tmp_path)
    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    data = {
        "metadata": {
            "chart_studio": {
                "image_studio": {"image_url": f"/api/image-studio/chart-covers/{image_id}.png"},
                "image_url": f"/api/charts/artifacts/{'b' * 64}.png",
            }
        }
    }
    assert service._resolve_image_path(data) == runtime.image_studio.artifact_path(image_id)


def test_resolve_image_path_falls_back_then_returns_none(tmp_path):
    runtime, _ = _runtime_with_studio(tmp_path)
    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    # Missing cover but valid chart artifact would be used next; here only a
    # non-existent chart url remains, so resolution must return None safely.
    data = {
        "metadata": {
            "chart_studio": {
                "image_studio": {
                    "image_url": "/api/image-studio/chart-covers/" + "c" * 64 + ".png"
                },
                "image_url": "/api/charts/artifacts/" + "d" * 64 + ".png",
            }
        }
    }
    assert service._resolve_image_path(data) is None


def test_resolve_image_path_ignores_missing_studio():
    service = SquarePublisherService(SimpleNamespace(running=False), enabled=True)
    assert service._resolve_image_path({"metadata": {}}) is None


def test_generate_missing_image_falls_back_to_chart_cover(tmp_path, monkeypatch):
    studio = ImageStudioService(tmp_path / "images")
    studio.artifact_dir.mkdir(parents=True, exist_ok=True)
    runtime = SimpleNamespace(image_studio=studio)

    class FakeChart:
        async def generate(self, symbol, market, interval):
            return {"report_id": "a" * 64, "symbol": symbol}, b"\x89PNG\r\n"

    runtime.chart_intelligence = FakeChart()

    created = {}

    def fake_create_chart_cover(report, chart_png):
        created["called"] = True
        return {"image_id": "f" * 64, "image_url": "/api/x.png"}

    monkeypatch.setattr(studio, "create_chart_cover", fake_create_chart_cover)
    monkeypatch.setenv("BMI_IMAGE_PROVIDER_URL", "")

    service = SquarePublisherService(runtime, enabled=True, image_posts_enabled=True)
    draft = SimpleNamespace(symbol="BTCUSDT")
    data = {"symbol": "BTCUSDT", "market": "spot"}

    path = asyncio.run(service._generate_missing_image(data, draft))
    assert created["called"] is True
    assert path == studio.artifact_path("f" * 64)
