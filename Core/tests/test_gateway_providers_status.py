"""Evidence-only gateway/provider status contract."""

from __future__ import annotations

from typing import Any

from xgpt_os.api.routes.models import _classify_status


def test_classification_distinguishes_edge_policy_from_key_errors() -> None:
    assert _classify_status(403, "Access denied by security policy") == (
        "edge_policy",
        "سیاست امنیتی شبکه/لبه",
    )
    assert _classify_status(403, "invalid api key")[0] == "auth"
    assert _classify_status(429, "credit balance exhausted")[0] == "quota"
    assert _classify_status(200, None) == ("ok", "پاسخ معتبر")
    assert _classify_status(0, "DNS failed")[0] == "network"


def test_route_is_registered_with_session_dependency(app: Any) -> None:
    paths = app.openapi()["paths"]
    assert "/api/v1/gateway/providers/status" in paths
    assert "get" in paths["/api/v1/gateway/providers/status"]


from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from xgpt_os.api.routes import models as models_routes  # noqa: E402


def test_gateway_state_translates_to_shared_provider_vocabulary() -> None:
    assert models_routes._provider_state_from_gateway_state("live") == "AVAILABLE"
    assert models_routes._provider_state_from_gateway_state("invalid") == "AUTH_FAILED"
    assert models_routes._provider_state_from_gateway_state("rate_limited") == "COOLDOWN"
    assert models_routes._provider_state_from_gateway_state("no_credits") == "COOLDOWN"
    assert models_routes._provider_state_from_gateway_state("network_error") == "DEGRADED"
    assert models_routes._provider_state_from_gateway_state("unexpected") == "UNVERIFIED"


@pytest.mark.asyncio
async def test_models_route_overlays_gateway_live_evidence_and_agrees_with_status(
    app_factory: Any, monkeypatch: Any
) -> None:
    class FakeRouter:
        configs = {
            "local-gateway": SimpleNamespace(api_key_env=""),
            "groq-auto": SimpleNamespace(api_key_env="GROQ_API_KEY"),
            "opencode-bridge": SimpleNamespace(api_key_env=""),
        }

        def list_models(self) -> list[dict[str, Any]]:
            return [
                {
                    "id": "local-gateway",
                    "name": "Local Gateway",
                    "configured": True,
                    "state": "UNVERIFIED",
                    "failure_reason": "stale",
                    "model_count": 31,
                },
                {
                    "id": "groq-auto",
                    "name": "Groq",
                    "configured": True,
                    "state": "DEGRADED",
                    "failure_reason": "stale direct probe",
                    "model_count": 1,
                },
                {
                    "id": "opencode-bridge",
                    "name": "OpenCode Bridge",
                    "configured": True,
                    "state": "AVAILABLE",
                    "failure_reason": None,
                    "model_count": 1,
                },
            ]

        def list_catalog(self) -> list[dict[str, Any]]:
            return []

        def usage_snapshot(self) -> dict[str, Any]:
            return {"routes": [], "totals": {}}

        def autoroute_snapshot(self) -> dict[str, Any]:
            return {
                "ready_count": 0,
                "ready_routes": [],
                "blocked_auth_providers": [],
                "cooling_providers": [],
            }

        def free_tier_report(self) -> dict[str, Any]:
            return {"routes": []}

        async def live_models(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "checked_at": "2026-12-16T00:00:00+00:00",
                "checked": 0,
                "responsive_count": 0,
                "excluded": {},
                "models": [],
                "rejected": [],
                "providers": [],
            }

    async def fake_evidence(request: Any) -> dict[str, Any]:
        return {
            "gateway": {"status": "ok", "latency_ms": 12, "model_count": 26},
            "gateway_live": {
                "checked_at": "2026-12-16T00:00:00+00:00",
                "live_free_count": 7,
                "providers": [
                    {
                        "provider": "groq",
                        "state": "live",
                        "http": 200,
                        "latency_ms": 40,
                        "summary_fa": "زنده",
                        "checked_at": "2026-12-16T00:00:00+00:00",
                    }
                ],
            },
        }

    monkeypatch.setattr(models_routes, "_gateway_evidence", fake_evidence)
    app = app_factory()
    app.state.unified_gateway._models = FakeRouter()
    with TestClient(app) as client:
        pair = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": "http://testserver"},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert pair.status_code == 200
        snapshot = client.get("/api/v1/models").json()
        status = client.get("/api/v1/gateway/providers/status").json()

    models_by_id = {row["id"]: row for row in snapshot["models"]}
    status_by_id = {row["id"]: row for row in status["providers"]}
    assert snapshot["state"] == "AVAILABLE"
    assert models_by_id["local-gateway"]["state"] == "AVAILABLE"
    assert models_by_id["local-gateway"]["state_source"] == "local_gateway_health"
    assert models_by_id["groq-auto"]["state"] == "AVAILABLE"
    assert models_by_id["groq-auto"]["state_source"] == "gateway_live"
    assert models_by_id["groq-auto"]["failure_reason"] is None
    assert models_by_id["opencode-bridge"]["state"] == "AVAILABLE"
    assert status_by_id["groq-auto"]["provider_state"] == "AVAILABLE"
    assert status_by_id["local-gateway"]["provider_state"] == "AVAILABLE"
