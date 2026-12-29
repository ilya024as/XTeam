"""SPA fallback must never mask unrouted API paths.

Regression: unknown ``/api/v1/*`` used to answer 200 + index.html, so
health probes and client fetches read the SPA shell as success.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os import app as app_module


@pytest.fixture(autouse=True)
def _temporary_frontend_dist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The PWA job builds dist separately; give this test a deterministic one."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>XGPT</body></html>", encoding="utf-8")
    monkeypatch.setattr(app_module, "FRONTEND_DIST", dist, raising=False)


def test_unknown_api_path_is_json_404(client: Any) -> None:
    response = client.get("/api/v1/definitely-not-a-route")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


def test_unknown_api_path_does_not_serve_spa(client: Any) -> None:
    response = client.get("/api/v1/models/unknown-subtree")
    assert response.status_code == 404
    assert "<html" not in response.text.lower()


def test_spa_routes_still_serve_html(client: Any) -> None:
    response = client.get("/some/spa/path")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_healthz_still_json(client: Any) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] in {"ok", "degraded"}


def test_known_api_route_wins_over_fallback(client: Any, authenticated: Any) -> None:
    headers = authenticated()
    response = client.get("/api/v1/actions", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")


def test_openapi_json_is_real_json_schema_not_spa(client: Any) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert not response.text.lstrip().startswith("<html")
    schema = response.json()
    assert schema["openapi"].startswith("3.")
    assert isinstance(schema["info"], dict)
    assert schema["info"].get("title")
    assert isinstance(schema["paths"], dict)
    assert "/api/v1/health" in schema["paths"]
    assert "/api/v1/actions" in schema["paths"]


def test_openapi_json_does_not_weaken_auth_boundaries(client: Any) -> None:
    schema = client.get("/openapi.json").json()
    # The schema must describe the protected route while the route itself
    # still refuses unauthenticated access.
    assert "/api/v1/actions" in schema["paths"]
    protected = client.get("/api/v1/actions")
    assert protected.status_code == 401
    assert protected.headers["content-type"].startswith("application/json")


def test_production_docs_path_never_serves_spa(
    app_factory: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist = tmp_path / "prod-dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>XGPT</body></html>", encoding="utf-8")
    monkeypatch.setattr(app_module, "FRONTEND_DIST", dist, raising=False)
    app = app_factory(settings={"environment": "production"})
    with TestClient(app) as prod_client:
        openapi = prod_client.get("/openapi.json")
        assert openapi.status_code == 200
        assert openapi.headers["content-type"].startswith("application/json")
        assert openapi.json()["openapi"].startswith("3.")
        docs = prod_client.get("/docs")
        assert docs.status_code == 404
        assert docs.headers["content-type"].startswith("application/json")
        spa = prod_client.get("/some/spa/path")
        assert spa.status_code == 200
        assert spa.headers["content-type"].startswith("text/html")
