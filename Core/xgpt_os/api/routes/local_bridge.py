"""Loopback OpenAI-compatible bridge for the local LiteLLM proxy.

LiteLLM runs inside the Ubuntu proot, which cannot execute Termux's
authenticated ``opencode`` CLI.  XGPT already owns the verified
``opencode-bridge`` provider and its free routes, so LiteLLM's ``auto-free``
group can delegate to that same engine over loopback instead of calling
edge-blocked providers or rate-limited public endpoints.

The endpoint is authenticated with ``LITELLM_MASTER_KEY`` (the shared value
between the XGPT service, the proot LiteLLM process and the provider
credentials file) and never touches the mission database or exposes a key.
"""

from __future__ import annotations

import json
import os
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from xgpt_os.api.routes._router import router as _api_router
from xgpt_os.providers.base import ChatMessage
from xgpt_os.providers.router import GatewayError, GatewayRequest

def _expected_token() -> str:
    return (
        os.environ.get("XGPT_LOCAL_BRIDGE_TOKEN")
        or os.environ.get("LITELLM_MASTER_KEY")
        or ""
    )


def _require_bridge_auth(request: Request) -> None:
    expected = _expected_token()
    header = request.headers.get("authorization", "")
    scheme, _, provided = header.partition(" ")
    if (
        not expected
        or scheme.lower() != "bearer"
        or not secrets.compare_digest(provided.strip(), expected)
    ):
        raise HTTPException(
            status_code=401,
            detail={"error": {"message": "Local bridge authentication required", "type": "authentication_error"}},
        )


def _content_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def _messages(payload: dict[str, Any]) -> list[ChatMessage]:
    raw = payload.get("messages")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="messages is required")
    result: list[ChatMessage] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user")
        if role == "developer":
            role = "system"
        if role not in {"system", "user", "assistant", "tool"}:
            role = "user"
        content = _content_text(item.get("content"))
        tool_call_id = item.get("tool_call_id")
        result.append(
            ChatMessage(
                role=role,
                content=content,
                tool_call_id=str(tool_call_id) if isinstance(tool_call_id, str) else None,
            )
        )
    if not result:
        raise HTTPException(status_code=400, detail="messages is required")
    return result


def _openai_error(message: str, status_code: int = 503, kind: str = "gateway_error") -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": kind}},
    )


@_api_router.post("/local-bridge/v1/chat/completions")
async def local_bridge_chat(request: Request) -> Any:
    _require_bridge_auth(request)
    try:
        payload = await request.json()
    except Exception:
        return _openai_error("Request body must be JSON", 400, "invalid_request_error")
    if not isinstance(payload, dict):
        return _openai_error("Request body must be a JSON object", 400, "invalid_request_error")
    messages = _messages(payload)
    model_router = getattr(request.app.state, "model_router", None)
    if model_router is None:
        return _openai_error("Local model router is not ready")
    max_tokens = payload.get("max_tokens")
    try:
        max_tokens_int = int(max_tokens) if max_tokens is not None else None
    except (TypeError, ValueError):
        max_tokens_int = None
    temperature = payload.get("temperature")
    try:
        temperature_float = float(temperature) if temperature is not None else 0.4
    except (TypeError, ValueError):
        temperature_float = 0.4
    gateway_request = GatewayRequest(
        messages=messages,
        task_kind="chat",
        language="fa",
        mode="assistant",
        max_tokens=max_tokens_int if max_tokens_int and max_tokens_int > 0 else 2048,
        temperature=temperature_float,
        stream=False,
        metadata={"providers": ["opencode-bridge"], "source": "litellm-local-bridge"},
    )
    try:
        result = await model_router.run(gateway_request)
    except GatewayError as exc:
        return _openai_error(str(exc), 503, exc.kind or "gateway_error")
    except Exception:
        return _openai_error("Local model router failed")

    created = int(time.time())
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    text = result.text or ""
    model_name = result.model_id or "auto-free"
    usage = result.usage if isinstance(result.usage, dict) else {}
    if "total_tokens" not in usage:
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        if prompt_tokens or completion_tokens:
            usage = {
                **usage,
                "total_tokens": prompt_tokens + completion_tokens,
            }
    if payload.get("stream"):
        async def events() -> AsyncIterator[str]:
            first = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_name,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": ""},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {json.dumps(first, ensure_ascii=False)}\n\n"
            for start in range(0, len(text), 64):
                piece = text[start : start + 64]
                chunk = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": piece},
                            "finish_reason": None,
                        }
                    ],
                }
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            last = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_name,
                "choices": [
                    {"index": 0, "delta": {}, "finish_reason": result.finish_reason or "stop"}
                ],
            }
            if usage:
                last["usage"] = usage
            yield f"data: {json.dumps(last, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": model_name,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": result.finish_reason or "stop",
            }
        ],
        "usage": usage,
    }
