import os
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

_HEALTH_PATHS = [
    "/internal/health",
    "/internal/health/llm",
    "/internal/health/stt",
    "/internal/health/tts",
]


def test_health_endpoints_exempt_when_key_configured():
    with mock.patch.dict(os.environ, {"AI_SERVICE_API_KEY": "test-secret"}):
        for path in _HEALTH_PATHS:
            resp = client.get(path)
            assert resp.status_code != 401, f"{path} returned 401 despite being a health endpoint"


def test_non_health_endpoint_requires_key():
    with mock.patch.dict(os.environ, {"AI_SERVICE_API_KEY": "test-secret"}):
        # No key -> 401
        resp = client.post("/internal/child-turn", json={})
        assert resp.status_code == 401, resp.status_code
        # Wrong key -> 401
        resp = client.post(
            "/internal/child-turn", json={}, headers={"X-API-Key": "wrong-key"}
        )
        assert resp.status_code == 401, resp.status_code
        # Correct key -> request proceeds (not 401)
        resp = client.post(
            "/internal/child-turn", json={}, headers={"X-API-Key": "test-secret"}
        )
        assert resp.status_code != 401, resp.status_code


def test_no_key_configured_skips_check():
    with mock.patch.dict(os.environ, {"AI_SERVICE_API_KEY": ""}):
        resp = client.post("/internal/child-turn", json={})
        assert resp.status_code != 401, resp.status_code
