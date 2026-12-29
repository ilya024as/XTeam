"""Permission center, registered actions and operation-approval
routes (the API face of the ExecutionGateway).
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import (
    Body,
    Depends,
    HTTPException,
    Request,
)

from xgpt_os.api.routes._common import _owned_mission
from xgpt_os.api.routes._router import router
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.policy import (
    ApprovalRequired,
    PolicyDecision,
    PolicyDenied,
)
from xgpt_os.core.tools import WorkspaceAccessError, WorkspaceIOError, tool_parameters
from xgpt_os.device.permissions import availability_map
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.schemas import (
    ActionApprovalConfirm,
    ActionApprovalDeny,
    ActionExecuteRequest,
    MissionApprovalRequest,
    PermissionGrantRequest,
)
from xgpt_os.security import require_session


@router.get("/actions", dependencies=[Depends(require_session)])
def list_registered_actions(request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    policy = request.app.state.policy_engine
    actions = []
    for spec in sorted(gateway.execution.actions.values(), key=lambda item: item.id):
        decision = policy.decide(spec, "user")
        actions.append(
            {
                "id": spec.id,
                "description": spec.description,
                "risk": spec.risk.value,
                "requires_approval": decision is PolicyDecision.REQUIRE_APPROVAL,
                "model_callable": spec.model_callable,
                "parameters": tool_parameters(spec.id),
            }
        )
    return {
        "enabled": bool(gateway.execution.actions),
        "actions": actions,
    }


# ---------------------------------------------------------------- Permission Center


def _permission_status(request: Request) -> dict[str, Any]:
    center: Any = request.app.state.permission_center
    registry: CapabilityRegistry = request.app.state.capability_registry
    return center.status(availability_map(registry.describe_all()))


@router.get("/permissions", dependencies=[Depends(require_session)])
def permission_center_status(request: Request) -> dict[str, Any]:
    """One-time onboarding + live grant/OS status for every capability group."""

    return _permission_status(request)


@router.post("/permissions/onboarding/complete", dependencies=[Depends(require_session)])
def permission_onboarding_complete(request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user("permission.onboarding.complete", {})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _permission_status(request)


@router.post("/permissions/{grant_id}/grant", dependencies=[Depends(require_session)])
def permission_grant(
    grant_id: str, body: PermissionGrantRequest, request: Request
) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        result = gateway.execute_user(
            "permission.grant",
            {
                "grant_id": grant_id,
                "acknowledged": bool(body.purpose_acknowledged),
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from missing
    except ValueError as invalid:
        raise HTTPException(status_code=422, detail=str(invalid)) from invalid
    return {"grant": result["grant"], "permissions": _permission_status(request)}


@router.post("/permissions/{grant_id}/deny", dependencies=[Depends(require_session)])
def permission_deny(grant_id: str, request: Request) -> dict[str, Any]:
    """Explicit 'not now' — recorded once, never re-asked automatically."""

    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        result = gateway.execute_user("permission.deny", {"grant_id": grant_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from missing
    return {"grant": result["grant"], "permissions": _permission_status(request)}


@router.post("/permissions/{grant_id}/revoke", dependencies=[Depends(require_session)])
def permission_revoke(grant_id: str, request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        result = gateway.execute_user("permission.revoke", {"grant_id": grant_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from missing
    except ValueError as invalid:
        raise HTTPException(status_code=409, detail=str(invalid)) from invalid
    return {"grant": result["grant"], "permissions": _permission_status(request)}


@router.post(
    "/missions/{mission_id}/approve-tool",
    dependencies=[Depends(require_session)],
)
async def approve_pending_tool(
    mission_id: str,
    request: Request,
    body: MissionApprovalRequest | None = Body(default=None),
) -> dict[str, Any]:
    """Approve the live Core-owned tool call and continue the mission."""

    manager = request.app.state.unified_gateway.missions
    _owned_mission(request, mission_id)
    # The approval path can execute a real subprocess (up to the tool timeout).
    # Keep it off the event loop so SSE delivery and other requests stay live.
    result = await asyncio.to_thread(
        manager.approve_pending_tool,
        mission_id,
        expected_approval_id=body.approval_id if body else None,
    )
    if not result.ok:
        raise HTTPException(
            status_code=409,
            detail={"code": result.status, "message": result.message},
        )
    resumed = (
        manager.resume_mission(mission_id) if result.status == "approved" else False
    )
    return {
        "approved": True,
        "already_applied": result.status == "already_applied",
        "resumed": resumed,
        "mission": result.mission or manager.get(mission_id),
    }


@router.post(
    "/missions/{mission_id}/deny-tool",
    dependencies=[Depends(require_session)],
)
async def deny_pending_tool(
    mission_id: str,
    request: Request,
    body: MissionApprovalRequest | None = Body(default=None),
) -> dict[str, Any]:
    """Deny the live approval once and stop the mission without executing it."""

    manager = request.app.state.unified_gateway.missions
    _owned_mission(request, mission_id)
    result = manager.deny_pending_tool(
        mission_id, expected_approval_id=body.approval_id if body else None
    )
    if not result.ok:
        raise HTTPException(
            status_code=409,
            detail={"code": result.status, "message": result.message},
        )
    return {
        "denied": True,
        "already_denied": result.status == "already_denied",
        "mission": result.mission or manager.get(mission_id),
    }


@router.post("/actions/{action_id}/execute", dependencies=[Depends(require_session)])
def execute_registered_action(
    action_id: str, body: ActionExecuteRequest, request: Request
) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        result = gateway.execute(
            action_id,
            dict(body.params),
            actor="user",
            approval_id=body.approval_id,
        )
        return {"status": "executed", "action_id": action_id, "result": result}
    except ApprovalRequired as pending:
        return {
            "status": "approval_required",
            "action_id": action_id,
            "approval_id": pending.approval_id,
        }
    except PolicyDenied as denied:
        raise HTTPException(status_code=403, detail=str(denied)) from denied
    except WorkspaceAccessError as denied:
        raise HTTPException(
            status_code=403,
            detail="دسترسی نوشتن در Workspace وجود ندارد؛ هیچ فایلی تغییر نکرد.",
        ) from denied
    except WorkspaceIOError as err:
        raise HTTPException(
            status_code=502,
            detail="عملیات فایل در Workspace با خطای سیستم‌عامل متوقف شد؛ هیچ فایلی تغییر نکرد.",
        ) from err
    except ValueError as invalid:
        raise HTTPException(status_code=422, detail=str(invalid)) from invalid
    except RuntimeError as failure:
        raise HTTPException(status_code=502, detail=str(failure)[:240]) from failure


@router.post("/approvals/{approval_id}/approve", dependencies=[Depends(require_session)])
def confirm_action_approval(
    approval_id: str, body: ActionApprovalConfirm, request: Request
) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    spec = gateway.execution.actions.get(body.action_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="Unknown action")
    try:
        validated = spec.validate(dict(body.params))
    except ValueError as invalid:
        raise HTTPException(status_code=422, detail=str(invalid)) from invalid
    ok = gateway.execution.approvals.approve(approval_id, body.action_id, validated, actor="user")
    if not ok:
        raise HTTPException(
            status_code=409,
            detail="Approval is expired, mismatched, or no longer pending",
        )
    return {"approved": True, "approval_id": approval_id}


@router.post("/approvals/{approval_id}/deny", dependencies=[Depends(require_session)])
def deny_action_approval(
    approval_id: str, body: ActionApprovalDeny, request: Request
) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    if not gateway.execution.approvals.deny(approval_id, body.action_id, actor="user"):
        raise HTTPException(
            status_code=409,
            detail="Approval is expired, mismatched, or no longer pending",
        )
    return {"denied": True, "approval_id": approval_id}
