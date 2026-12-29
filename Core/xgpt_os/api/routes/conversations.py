"""Conversation lifecycle and message routes."""

from __future__ import annotations

from typing import Any

from fastapi import (
    Body,
    Depends,
    HTTPException,
    Request,
)

from xgpt_os.api.routes._common import _owned_conversation, _resolve_current_conversation
from xgpt_os.api.routes._router import router
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.policy import PolicyDenied
from xgpt_os.database import Database
from xgpt_os.security import require_session


def _conversation_payload(row: Any) -> dict[str, Any]:
    archived = row["archived"] if "archived" in row.keys() else 0
    return {
        "id": row["id"],
        "title": row["title"],
        "archived": bool(archived),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _conversation_messages(rows: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": row["id"],
            "mission_id": row["mission_id"],
            "role": row["role"],
            "content": row["content"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


@router.get("/conversations/current", dependencies=[Depends(require_session)])
def current_conversation(request: Request) -> dict[str, Any]:
    database: Database = request.app.state.database
    conversation_id = _resolve_current_conversation(request)
    row = database.get_conversation(conversation_id)
    return {
        "conversation": _conversation_payload(row),
        "messages": _conversation_messages(
            database.list_conversation_messages(conversation_id, limit=200)
        ),
    }


@router.get("/conversations", dependencies=[Depends(require_session)])
def list_conversations(request: Request) -> dict[str, Any]:
    query = request.query_params.get("query", "").strip()
    include_archived = request.query_params.get("archived", "0") == "1"
    rows = request.app.state.database.list_conversations(
        request.state.session_token_hash,
        limit=100,
        query=query,
        include_archived=include_archived,
    )
    return {"conversations": [_conversation_payload(row) for row in rows]}


@router.post("/conversations", status_code=201, dependencies=[Depends(require_session)])
def create_conversation(request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    database: Database = request.app.state.database
    try:
        result = gateway.execute_user(
            "conversation.create",
            {"owner_token_hash": request.state.session_token_hash},
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            database.get_conversation(result["conversation_id"])
        )
    }


@router.post(
    "/conversations/{conversation_id}/activate",
    dependencies=[Depends(require_session)],
)
def activate_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    row = _owned_conversation(request, conversation_id)
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "conversation.activate",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"conversation": _conversation_payload(row)}


@router.patch(
    "/conversations/{conversation_id}", dependencies=[Depends(require_session)]
)
def rename_conversation(
    conversation_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    title = str(body.get("title", "")).strip()
    if not title or len(title) > 120:
        raise HTTPException(status_code=400, detail="Title must be 1-120 characters")
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "conversation.rename",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
                "title": title,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            request.app.state.database.get_conversation(conversation_id)
        )
    }


@router.post(
    "/conversations/{conversation_id}/archive",
    dependencies=[Depends(require_session)],
)
def archive_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "conversation.archive",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            request.app.state.database.get_conversation(conversation_id)
        )
    }


@router.post(
    "/conversations/{conversation_id}/restore",
    dependencies=[Depends(require_session)],
)
def restore_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "conversation.restore",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            request.app.state.database.get_conversation(conversation_id)
        )
    }


@router.delete(
    "/conversations/{conversation_id}", dependencies=[Depends(require_session)]
)
def delete_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    if request.query_params.get("confirm") != "1":
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    _owned_conversation(request, conversation_id)
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "conversation.delete",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    return {"deleted": True, "conversation_id": conversation_id}


@router.get(
    "/conversations/{conversation_id}/messages",
    dependencies=[Depends(require_session)],
)
def conversation_messages(conversation_id: str, request: Request) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    rows = request.app.state.database.list_conversation_messages(
        conversation_id, limit=500
    )
    return {"messages": _conversation_messages(rows)}
