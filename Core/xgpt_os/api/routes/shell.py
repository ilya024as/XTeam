"""Workspace shell history and interactive PTY session routes (SSE)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import (
    Body,
    Depends,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import StreamingResponse

from xgpt_os.api.routes._router import router
from xgpt_os.device.pty_sessions import MAX_SESSIONS as PTY_MAX_SESSIONS
from xgpt_os.device.pty_sessions import (
    PtySessionManager,
    PtyUnavailableError,
    SessionClosedError,
    SessionLimitError,
)
from xgpt_os.device.shell import ShellService
from xgpt_os.schemas import ShellSessionCreate, ShellSessionInput, ShellSessionResize
from xgpt_os.security import require_session


@router.get("/shell/workspace", dependencies=[Depends(require_session)])
def shell_workspace(request: Request) -> dict[str, Any]:
    shell: ShellService = request.app.state.shell_service
    return {"workspace": str(shell.workspace_path())}


@router.get("/workspace", dependencies=[Depends(require_session)])
def workspace_detail(request: Request) -> dict[str, Any]:
    """Read-only view of the one canonical workspace shared by every path.

    The listing goes through :class:`WorkspaceTools` so secret/database files
    and excluded build/VCS directories keep the same filters as AI tools.
    Nothing here writes, executes or approves an action.
    """

    shell: ShellService = request.app.state.shell_service
    tools = request.app.state.workspace_tools
    workspace = shell.workspace_path()
    listing = tools.list({"path": ".", "limit": 200})
    return {
        "workspace": str(workspace),
        "ai_root": str(tools.root),
        "shared": workspace.resolve() == tools.root.resolve(),
        "entries": listing["entries"],
        "truncated": listing["truncated"],
    }


@router.get("/shell/history", dependencies=[Depends(require_session)])
def shell_history(request: Request) -> dict[str, Any]:
    shell: ShellService = request.app.state.shell_service
    return {"items": shell.list_history(limit=100)}


# ------------------------------------------------- interactive terminal (PTY)
def _pty_manager(request: Request) -> PtySessionManager:
    """The human terminal owns one PTY manager; the model has no route here."""

    if not request.app.state.settings.enable_terminal_sessions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ترمینال تعاملی روی این Runtime غیرفعال است.",
        )
    return request.app.state.shell_service.sessions


def _pty_session(manager: PtySessionManager, session_id: str):
    try:
        return manager.require(session_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="نشست ترمینال پیدا نشد یا بسته شده است.",
        ) from exc


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/shell/sessions", dependencies=[Depends(require_session)])
def list_shell_sessions(request: Request) -> dict[str, Any]:
    manager = _pty_manager(request)
    return {"items": manager.list(), "max_sessions": PTY_MAX_SESSIONS}


@router.post("/shell/sessions", dependencies=[Depends(require_session)])
def create_shell_session(
    request: Request,
    body: ShellSessionCreate | None = Body(default=None),
) -> dict[str, Any]:
    manager = _pty_manager(request)
    payload = body or ShellSessionCreate()
    try:
        session = manager.create(
            cwd=payload.cwd,
            cols=payload.cols,
            rows=payload.rows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SessionLimitError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PtyUnavailableError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"ترمینال باز نشد: {exc}",
        ) from exc
    return {"session": session.to_json()}


@router.delete("/shell/sessions/{session_id}", dependencies=[Depends(require_session)])
def delete_shell_session(session_id: str, request: Request) -> dict[str, Any]:
    manager = _pty_manager(request)
    closed = manager.close(session_id)
    if not closed:
        raise HTTPException(status_code=404, detail="نشست ترمینال پیدا نشد.")
    return {"closed": True, "session_id": session_id}


@router.post(
    "/shell/sessions/{session_id}/input",
    dependencies=[Depends(require_session)],
)
def shell_session_input(
    session_id: str,
    request: Request,
    body: ShellSessionInput,
) -> dict[str, Any]:
    manager = _pty_manager(request)
    session = _pty_session(manager, session_id)
    try:
        written = session.write(body.data)
    except SessionClosedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"written": written, "alive": session.alive}


@router.post(
    "/shell/sessions/{session_id}/resize",
    dependencies=[Depends(require_session)],
)
def shell_session_resize(
    session_id: str,
    request: Request,
    body: ShellSessionResize,
) -> dict[str, Any]:
    manager = _pty_manager(request)
    session = _pty_session(manager, session_id)
    cols, rows = session.resize(body.cols, body.rows)
    return {"cols": cols, "rows": rows}


@router.get(
    "/shell/sessions/{session_id}/stream",
    dependencies=[Depends(require_session)],
)
async def shell_session_stream(
    session_id: str,
    request: Request,
    cursor: int = 0,
    max_seconds: int = 25,
) -> StreamingResponse:
    """Bounded SSE stream of raw terminal bytes.

    Each connection closes after ``max_seconds`` (25 by default) and the client
    reconnects with the last cursor it received. A bounded stream survives
    mobile doze, proxy buffering and a backgrounded WebView without leaking an
    unbounded request.
    """

    manager = _pty_manager(request)
    session = _pty_session(manager, session_id)
    start_cursor = max(0, int(cursor))
    duration = max(1, min(60, int(max_seconds)))

    async def events() -> AsyncIterator[str]:
        nonlocal start_cursor
        deadline = time.monotonic() + duration
        last_ping = time.monotonic()
        while True:
            if await request.is_disconnected():
                return
            next_cursor, text, reset = session.read_since(start_cursor)
            if text or reset:
                yield _sse(
                    "output",
                    {
                        "cursor": next_cursor,
                        "data": text,
                        "reset": reset,
                        "alive": session.alive,
                    },
                )
                start_cursor = next_cursor
            if not session.alive and not text:
                yield _sse(
                    "exit",
                    {
                        "cursor": start_cursor,
                        "exit_code": session.exit_code,
                        "signal": session.signal,
                    },
                )
                return
            now = time.monotonic()
            if now >= deadline:
                yield _sse(
                    "end",
                    {"cursor": start_cursor, "alive": session.alive},
                )
                return
            if now - last_ping >= 15:
                yield ": keep-alive\n\n"
                last_ping = now
            await asyncio.sleep(0.08)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
