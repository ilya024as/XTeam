"""Dashboard diagnostics must trust a fresh live probe over stale state."""

from __future__ import annotations

from typing import Any

from xgpt_os.core.diagnostics import SystemDiagnostics


class _Router:
    def __init__(self, live: dict[str, Any] | None) -> None:
        self._live = live

    def aggregate_state(self) -> str:
        return "DEGRADED"

    def list_models(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "local-gateway",
                "state": "DEGRADED",
                "failure_reason": "403 auth on another provider",
                "cost_class": "free",
            }
        ]

    def live_report_snapshot(self) -> dict[str, Any] | None:
        return self._live


def _providers(live: dict[str, Any] | None) -> dict[str, Any]:
    diagnostics = object.__new__(SystemDiagnostics)
    diagnostics.router = _Router(live)  # type: ignore[assignment]
    return diagnostics._providers()


def test_fresh_live_probe_overrides_stale_degraded_state() -> None:
    row = _providers(
        {
            "checked_at": "2026-12-16T00:00:00Z",
            "models": [{"route_key": "local-gateway::default", "responsive": True}],
            "providers": [{"provider_id": "local-gateway", "ok": True}],
            "cache_age_seconds": 12,
        }
    )
    assert row["status"] == "ok"
    assert "1 مدل پاسخگو" in row["detail"]
    assert row["evidence"]["live_responsive_routes"] == ["local-gateway::default"]
    assert row["evidence"]["live_healthy_providers"] == ["local-gateway"]


def test_without_live_evidence_the_verdict_stays_honest() -> None:
    row = _providers(None)
    assert row["status"] == "warning"
    assert row["evidence"]["aggregate_state"] == "DEGRADED"
