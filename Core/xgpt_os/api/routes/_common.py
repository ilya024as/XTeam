"""Shared conversation/mission ownership helpers for the API routes.

Used by the conversations, missions and permissions modules; these
helpers enforce the I1 ownership boundary (404 for records the caller
does not own) and must never perform a mutation themselves.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.database import Database


def _owned_conversation(request: Request, conversation_id: str) -> Any:
    database: Database = request.app.state.database
    row = database.get_conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    token_hash = request.state.session_token_hash
    owner = row["owner_token_hash"] if "owner_token_hash" in row.keys() else None
    if owner not in (None, token_hash):
        raise HTTPException(status_code=403, detail="Conversation belongs to another session")
    database.claim_conversation(token_hash, conversation_id)
    return database.get_conversation(conversation_id)


def _owned_mission(request: Request, mission_id: str) -> Any:
    """Return a mission only when the current session owns its conversation.

    Mission mutation endpoints (read history, approve/deny tool calls, cancel,
    delete) previously accepted any authenticated session. Ownership lives on
    the parent conversation, so derive it the same way conversations do and
    refuse cross-session access with 403.
    """

    database: Database = request.app.state.database
    row = database.get_mission(mission_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    keys = row.keys() if hasattr(row, "keys") else ()
    conversation_id = row["conversation_id"] if "conversation_id" in keys else None
    if not conversation_id:
        # No ownership evidence exists for a mission without a conversation.
        # Do not expose it to an arbitrary session.
        raise HTTPException(status_code=403, detail="Mission belongs to another session")
    token_hash = request.state.session_token_hash
    conversation = database.get_conversation(str(conversation_id))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    owner = conversation["owner_token_hash"] if "owner_token_hash" in conversation.keys() else None
    if owner not in (None, token_hash):
        raise HTTPException(status_code=403, detail="Mission belongs to another session")
    database.claim_conversation(token_hash, str(conversation_id))
    return row


def _resolve_current_conversation(request: Request) -> str:
    """Resolve the session's stable conversation, creating one on first use."""
    database: Database = request.app.state.database
    token_hash = request.state.session_token_hash
    current = database.get_session_conversation(token_hash)
    if current and database.get_conversation(current) is not None:
        return current
    gateway: UnifiedGateway = request.app.state.unified_gateway
    recent = database.list_conversations(token_hash, limit=1)
    if recent:
        conversation_id = str(recent[0]["id"])
        gateway.execute_user(
            "conversation.claim",
            {"conversation_id": conversation_id, "owner_token_hash": token_hash},
        )
        return conversation_id
    created = gateway.execute_user(
        "conversation.create", {"owner_token_hash": token_hash}
    )
    return str(created["conversation_id"])
