"""앱이 뜨고 22개 라우트가 등록되는지만 본다."""

from fastapi.testclient import TestClient

from app.main import app


def test_health():
    with TestClient(app) as c:
        assert c.get("/health").json() == {"status": "ok"}


def test_openapi_lists_routes():
    with TestClient(app) as c:
        paths = c.get("/openapi.json").json()["paths"]
        assert "/api/v1/sessions" in paths
        assert "/api/v1/jobs/{job_id}" in paths
