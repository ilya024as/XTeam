"""Device capability discovery/remediation, device providers and
assistant capability/plan routes.
"""

from __future__ import annotations

from typing import Any

from fastapi import (
    Body,
    Depends,
    HTTPException,
    Request,
)

from xgpt_os.api.routes._router import router
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.security import require_session


@router.get("/capabilities", dependencies=[Depends(require_session)])
def list_capabilities(request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    return {"capabilities": registry.list()}


@router.get("/device/providers", dependencies=[Depends(require_session)])
def device_providers_status(request: Request) -> dict[str, Any]:
    """Health snapshot of independent device access providers."""

    providers = request.app.state.device_providers
    return {"providers": providers.snapshot()}


@router.post("/device/providers/refresh", dependencies=[Depends(require_session)])
def device_providers_refresh(request: Request) -> dict[str, Any]:
    """Re-probe every provider with backoff (force=True bypasses backoff)."""

    providers = request.app.state.device_providers
    providers.refresh_all(force=True)
    return {"providers": providers.snapshot()}


@router.post("/capabilities/{capability_id}/check", dependencies=[Depends(require_session)])
def check_capability(capability_id: str, request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    record, detail = registry.check(capability_id)
    if record is None:
        request.app.state.database.add_audit(
            "user", "capability.check", "DENY", {"capability_id": capability_id}
        )
        raise HTTPException(status_code=404, detail="Unknown capability")
    request.app.state.database.add_audit(
        "user",
        "capability.check",
        "DENY" if record.get("probe_refused") else record["state"],
        {
            "capability_id": capability_id,
            "probe_kind": record.get("probe_kind"),
            "transport": record.get("transport"),
            **(
                {"probe_refused": True}
                if record.get("probe_refused")
                else {}
            ),
        },
    )
    return {"capability": record, "test_detail": record.get("test_detail", detail)}


@router.post("/capabilities/{capability_id}/remediate", dependencies=[Depends(require_session)])
def remediate_capability(capability_id: str, request: Request) -> dict[str, Any]:
    """Re-probe a blocked capability; never mutate the device.

    The Doze allowlist is changed only by the typed ``shizuku.doze.whitelist``
    action through ExecutionGateway with a one-time approval.
    """
    registry: CapabilityRegistry = request.app.state.capability_registry
    record, detail = registry.remediate(capability_id)
    if record is None:
        request.app.state.database.add_audit(
            "user", "capability.remediate", "DENY", {"capability_id": capability_id}
        )
        raise HTTPException(status_code=404, detail="Unknown capability")
    request.app.state.database.add_audit(
        "user",
        "capability.remediate",
        "DENY" if record.get("probe_refused") else record["state"],
        {
            "capability_id": capability_id,
            "probe_kind": record.get("probe_kind"),
            "transport": record.get("transport"),
            **(
                {"probe_refused": True}
                if record.get("probe_refused")
                else {}
            ),
        },
    )
    return {"capability": record, "test_detail": record.get("test_detail", detail)}


@router.post("/capabilities/check-all", dependencies=[Depends(require_session)])
def check_all_termux_capabilities(request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    checked = registry.check_all_termux()
    request.app.state.database.add_audit(
        "user",
        "capability.check_all",
        "ALLOW",
        {"checked_count": len(checked)},
    )
    return {"checked": checked, "capabilities": registry.list()}


@router.get("/assistant/capability-model", dependencies=[Depends(require_session)])
def assistant_capability_model(request: Request) -> dict[str, Any]:
    """Unified capability model: five states, explicit environment and evidence."""

    orchestrator = request.app.state.orchestrator
    capabilities = orchestrator.describe_capabilities()
    return {
        "capabilities": capabilities,
        "states": sorted(CapabilityRegistry.AVAILABILITY_STATES),
    }


@router.post("/assistant/plan", dependencies=[Depends(require_session)])
def assistant_plan(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """Explain what Core would do; this endpoint never executes an action."""

    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text is required")
    orchestrator = request.app.state.orchestrator
    plan = orchestrator.plan(text)
    return {"plan": plan.to_dict(), "executed": False}


@router.post("/assistant/inspect", dependencies=[Depends(require_session)])
def assistant_inspect(request: Request) -> dict[str, Any]:
    """Run the read-only device inspection used by natural-language requests."""

    registry: CapabilityRegistry = request.app.state.capability_registry
    orchestrator = request.app.state.orchestrator
    results = registry.check_inspection()
    report = orchestrator.inspection_report(results)
    verified = orchestrator.verify_device_check(results)
    request.app.state.database.add_audit(
        "user",
        "assistant.inspect",
        "VERIFIED" if verified else "UNVERIFIED",
        {"checked_count": len(results)},
    )
    return {
        "report": report,
        "verified": verified,
        "checked": [
            {
                "id": item["capability"]["id"],
                "availability": CapabilityRegistry.availability_for(
                    str(item["capability"]["state"])
                ),
                "error": item["capability"].get("failure_reason"),
            }
            for item in results
        ],
    }
