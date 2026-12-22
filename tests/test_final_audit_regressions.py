"Safety regressions found during the final audit; never call a real publisher."

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.image_providers import OptionalHttpImageProvider


@pytest.mark.parametrize(
    "path",
    [
        "/api/content-drafts/draft-a/queue-publish",
        "/api/publish-records/publish-a/execute",
    ],
)
def test_legacy_publisher_endpoints_require_authorized_operator(path):
    publisher = SimpleNamespace(
        queue=AsyncMock(return_value="publish-a"),
        publish=AsyncMock(return_value={"status": "disabled"}),
    )
    auth = SimpleNamespace(check=lambda *args: SimpleNamespace(allowed=False, reason="denied"))
    runtime = SimpleNamespace(
        square_publisher=publisher, telegram_review=SimpleNamespace(auth=auth)
    )
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = runtime
    with TestClient(app) as client:
        assert client.post(path).status_code == 422
        assert client.post(path, params={"user_id": 999, "chat_id": 999}).status_code == 403
    publisher.queue.assert_not_awaited()
    publisher.publish.assert_not_awaited()


@pytest.mark.parametrize(
    "path,method",
    [
        ("/api/content-drafts/draft-a/queue-publish", "queue"),
        ("/api/publish-records/publish-a/execute", "publish"),
    ],
)
def test_legacy_publisher_endpoints_audit_authorized_calls(path, method):
    publisher = SimpleNamespace(
        queue=AsyncMock(return_value="publish-a"),
        publish=AsyncMock(return_value={"status": "disabled"}),
    )
    auth = SimpleNamespace(check=lambda *args: SimpleNamespace(allowed=True))
    audit = AsyncMock()
    runtime = SimpleNamespace(
        square_publisher=publisher,
        telegram_review=SimpleNamespace(auth=auth),
        operations=SimpleNamespace(audit=audit),
    )
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = runtime
    with TestClient(app) as client:
        response = client.post(path, params={"user_id": 1, "chat_id": 2})
    assert response.status_code == 200
    getattr(publisher, method).assert_awaited_once()
    audit.assert_awaited_once()


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://localhost/image",
        "file://localhost/image",
        "https:///image",
        "http://remote.example/image",
        "https://user:password@remote.example/image",
    ],
)
def test_http_image_provider_rejects_unsafe_endpoint(endpoint):
    assert not OptionalHttpImageProvider(endpoint=endpoint).status()["available"]


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:8188/image",
        "http://localhost:8188/image",
        "https://remote.example/image",
    ],
)
def test_http_image_provider_accepts_explicit_secure_or_loopback_endpoint(endpoint):
    assert OptionalHttpImageProvider(endpoint=endpoint).status()["available"]
