"""Memory CRUD/versions and audit log routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import Depends, HTTPException, Request

from xgpt_os.api.routes._router import router
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.memory import ReservedMemoryError, SensitiveDataError
from xgpt_os.core.policy import PolicyDenied
from xgpt_os.schemas import MemoryCreate
from xgpt_os.security import require_session


@router.get("/memory", dependencies=[Depends(require_session)])
def list_memory(request: Request, q: str = "") -> dict[str, Any]:
    query = q[:100]
    return {"items": request.app.state.memory_manager.search(query)}


@router.post("/memory", status_code=201, dependencies=[Depends(require_session)])
def create_memory(body: MemoryCreate, request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        result = gateway.execute_user(
            "memory.save",
            {
                "category": body.category,
                "title": body.title,
                "content": body.content,
                "tags": list(body.tags),
                "confidence": body.confidence,
                "kind": body.kind,
            },
        )
    except (ReservedMemoryError, SensitiveDataError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"item": result["item"]}


@router.delete("/memory/{memory_id}", dependencies=[Depends(require_session)])
def delete_memory(memory_id: str, request: Request) -> dict[str, bool]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        # Soft delete: a direct user delete stays reversible through
        # /memory/{id}/restore, matching the in-chat approval wording and the
        # project rule that user data is never destroyed silently.
        gateway.execute_user("memory.delete", {"memory_id": memory_id, "hard": False})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Memory item not found") from exc
    return {"deleted": True}


@router.put("/memory/{memory_id}", dependencies=[Depends(require_session)])
def update_memory(memory_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        result = gateway.execute_user(
            "memory.update", {"memory_id": memory_id, "patch": body}
        )
    except (ReservedMemoryError, SensitiveDataError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        message = str(exc)
        status_code = 404 if "not found" in message else 422
        raise HTTPException(status_code=status_code, detail=message) from exc
    return {"item": result["item"]}


@router.post("/memory/{memory_id}/restore", dependencies=[Depends(require_session)])
def restore_memory(memory_id: str, request: Request) -> dict[str, bool]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user("memory.restore", {"memory_id": memory_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=404, detail="Memory item not found or not deleted"
        ) from exc
    return {"restored": True}


@router.get("/memory/{memory_id}/versions", dependencies=[Depends(require_session)])
def memory_versions(memory_id: str, request: Request) -> dict[str, Any]:
    return {"versions": request.app.state.memory_manager.versions(memory_id)}


@router.get("/audit", dependencies=[Depends(require_session)])
def audit_log(request: Request) -> dict[str, Any]:
    rows = request.app.state.database.list_audit()
    return {
        "items": [
            {
                "id": row["id"],
                "actor": row["actor"],
                "action": row["action"],
                "decision": row["decision"],
                "mission_id": row["mission_id"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }
