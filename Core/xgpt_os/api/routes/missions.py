"""Mission lifecycle, messages and SSE event routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from xgpt_os.api.routes._common import (
    _owned_conversation,
    _owned_mission,
    _resolve_current_conversation,
)
from xgpt_os.api.routes._router import router
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.policy import PolicyDenied
from xgpt_os.database import Database
from xgpt_os.schemas import MissionCreate
from xgpt_os.security import require_session


@router.get("/missions", dependencies=[Depends(require_session)])
def list_missions(request: Request) -> dict[str, Any]:
    manager = request.app.state.unified_gateway.missions
    token_hash = request.state.session_token_hash
    return {
        "missions": manager.list(token_hash=token_hash),
        "total": manager.count(token_hash=token_hash),
    }


@router.post("/missions", status_code=202, dependencies=[Depends(require_session)])
async def create_mission(body: MissionCreate, request: Request) -> dict[str, Any]:
    if body.conversation_id:
        conversation = _owned_conversation(request, body.conversation_id)
        conversation_id = str(conversation["id"])
        request.app.state.unified_gateway.execute_user(
            "conversation.activate",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    else:
        conversation_id = _resolve_current_conversation(request)
    mission = await request.app.state.unified_gateway.chat(
        body, conversation_id=conversation_id
    )
    return {"mission": mission}


@router.get("/missions/{mission_id}", dependencies=[Depends(require_session)])
def get_mission(mission_id: str, request: Request) -> dict[str, Any]:
    row = _owned_mission(request, mission_id)
    return {"mission": request.app.state.unified_gateway.missions.serialize(row)}


@router.get("/missions/{mission_id}/messages", dependencies=[Depends(require_session)])
def list_messages(mission_id: str, request: Request) -> dict[str, Any]:
    _owned_mission(request, mission_id)
    rows = request.app.state.database.list_messages(mission_id)
    return {
        "messages": [
            {
                "id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }


@router.get(
    "/missions/{mission_id}/event-history", dependencies=[Depends(require_session)]
)
def mission_event_history(mission_id: str, request: Request) -> dict[str, Any]:
    """Return bounded durable event history so terminal missions can be restored."""

    database: Database = request.app.state.database
    _owned_mission(request, mission_id)
    rows = database.list_events(mission_id, 0, 200)
    return {
        "events": [
            {
                "id": int(row["id"]),
                "mission_id": row["mission_id"],
                "event_type": row["event_type"],
                "message": row["message"],
                "data": json.loads(row["data_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }


@router.get("/missions/{mission_id}/telemetry", dependencies=[Depends(require_session)])
def mission_telemetry(mission_id: str, request: Request) -> dict[str, Any]:
    """Backend-backed execution telemetry for the live mission UI."""

    _owned_mission(request, mission_id)
    manager = request.app.state.unified_gateway.missions
    telemetry = manager.telemetry(mission_id)
    if telemetry is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    started = getattr(request.app.state, "started_at", None)
    try:
        database_ok = bool(request.app.state.database.health())
    except Exception:
        database_ok = False
    runtime_health = {
        "status": "ok" if database_ok else "degraded",
        "database": database_ok,
        "started_at": started,
        "uptime_seconds": round(max(0.0, __import__("time").time() - started), 1) if started else None,
        "pid": __import__("os").getpid(),
        "mission_tasks": len(getattr(manager, "_tasks", {})),
    }
    return {"telemetry": telemetry, "runtime_health": runtime_health}


@router.get("/missions/{mission_id}/events", dependencies=[Depends(require_session)])
async def mission_events(mission_id: str, request: Request) -> StreamingResponse:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    manager = gateway.missions
    # Ownership is checked before the subscription is opened, so a session can
    # only ever be woken by events of a mission it already owns.
    _owned_mission(request, mission_id)
    subscription = gateway.subscribe(kind="mission", mission_id=mission_id)
    raw_last_id = request.headers.get("last-event-id", request.query_params.get("after", "0"))
    try:
        last_id = max(0, int(raw_last_id))
    except ValueError:
        last_id = 0
    database: Database = request.app.state.database

    async def event_stream():
        nonlocal last_id
        last_heartbeat = asyncio.get_running_loop().time()
        try:
            while True:
                if await request.is_disconnected():
                    return
                rows = database.list_events(mission_id, last_id)
                for row in rows:
                    last_id = int(row["id"])
                    payload = {
                        "id": last_id,
                        "mission_id": row["mission_id"],
                        "event_type": row["event_type"],
                        "message": row["message"],
                        "data": json.loads(row["data_json"]),
                        "created_at": row["created_at"],
                    }
                    event_data = json.dumps(payload, ensure_ascii=False)
                    yield (f"id: {last_id}\nevent: {row['event_type']}\ndata: {event_data}\n\n")
                current = manager.get(mission_id)
                if current is None or current["status"] in {
                    "completed",
                    "blocked_provider",
                    "awaiting_review",
                    "failed",
                    "cancelled",
                    "interrupted",
                }:
                    if not database.list_events(mission_id, last_id, 1):
                        return
                now = asyncio.get_running_loop().time()
                if now - last_heartbeat >= 15:
                    yield ": keep-alive\n\n"
                    last_heartbeat = now
                # The table stays the source of truth: the next pass re-reads
                # it, so a late or lost signal costs latency, never an event.
                # The bus only lets us wake in milliseconds instead of waiting
                # out the full poll interval — so discard what it carried:
                # without this the queue would grow forever and wait() would
                # stop blocking at all (a busy loop at 100% CPU).
                await subscription.wait(timeout=0.25)
                subscription.drain()
        finally:
            # A closed generator must stop delivering: an abandoned stream
            # would otherwise keep a subscription (and its buffer) alive.
            subscription.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/missions/{mission_id}/cancel", dependencies=[Depends(require_session)])
async def cancel_mission(mission_id: str, request: Request) -> dict[str, Any]:
    _owned_mission(request, mission_id)
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        await gateway.execute_user_async("mission.cancel", {"mission_id": mission_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409, detail="Mission cannot be cancelled in its current state"
        ) from exc
    return {"cancelled": True}


@router.delete("/missions/{mission_id}", dependencies=[Depends(require_session)])
async def delete_mission(mission_id: str, request: Request) -> dict[str, bool]:
    _owned_mission(request, mission_id)
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        await gateway.execute_user_async("mission.delete", {"mission_id": mission_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Mission not found") from exc
    return {"deleted": True}
