"""Single-gateway integrity check (Mission 22).

XGPT must have exactly one ``ModelRouter`` authority and exactly one
``ExecutionGateway`` authority in a running app. This module inspects live
references from ``app.state`` and reports a structured, read-only verdict; it
never builds a second router or repairs wiring.
"""

from __future__ import annotations

from typing import Any


def model_router_integrity(state: Any) -> dict[str, Any]:
    """Verify every Core subsystem points at the single ModelRouter instance."""

    router = getattr(state, "model_router", None)
    if router is None:
        return {
            "state": "FAIL",
            "reason": "model_router missing from app state",
            "checks": {"router_present": False},
        }

    checks: dict[str, bool] = {"router_present": True}

    unified = getattr(state, "unified_gateway", None)
    checks["unified_gateway.models"] = getattr(unified, "models", None) is router

    mission_manager = getattr(state, "mission_manager", None)
    checks["mission_manager.router"] = getattr(mission_manager, "router", None) is router

    diagnostics = getattr(state, "diagnostics", None)
    checks["diagnostics.router"] = getattr(diagnostics, "router", None) is router

    autopilot = getattr(state, "autopilot", None)
    checks["autopilot.router"] = getattr(autopilot, "router", None) in {None, router}

    self_engineering = getattr(state, "self_engineering", None)
    graph = getattr(self_engineering, "graph_builder", None)
    if graph is not None and hasattr(graph, "model_router"):
        checks["self_engineering.graph_builder.model_router"] = (
            getattr(graph, "model_router", None) is router
        )

    # DashboardHealthAgent resolves ``model_router`` lazily from app.state, so
    # the reference it will read must be this exact instance.
    checks["app_state.model_router"] = getattr(state, "model_router", None) is router

    failed = sorted(name for name, ok in checks.items() if not ok)
    return {
        "state": "PASS" if not failed else "FAIL",
        "checks": checks,
        "failed": failed,
        "router_type": type(router).__name__,
        "route_count": len(getattr(router, "routes", {}) or {}),
        "provider_count": len(getattr(router, "providers", {}) or {}),
    }


def gateway_integrity(state: Any) -> dict[str, Any]:
    """Verify the unified facade delegates to the single execution gateway."""

    unified = getattr(state, "unified_gateway", None)
    execution = getattr(state, "execution_gateway", None)
    policy = getattr(state, "policy_engine", None)
    missions = getattr(state, "mission_manager", None)
    checks = {
        "unified_gateway_present": unified is not None,
        "execution_identity": getattr(unified, "execution", None) is execution,
        "policy_engine_identity": getattr(execution, "policy", None) is policy,
        "sao_missions_identity": getattr(unified, "missions", None) is missions,
    }
    router_report = model_router_integrity(state)
    failed = sorted(name for name, ok in checks.items() if not ok)
    if router_report["state"] != "PASS":
        failed = sorted([*failed, "model_router_integrity"])
    return {
        "state": "PASS" if not failed else "FAIL",
        "checks": checks,
        "failed": failed,
        "model_router": router_report,
    }
