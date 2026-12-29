"""Read-only live stream of verification gate state.

This route never executes tests and never returns raw log content or local
filesystem paths. It only reads bounded, parsed summaries from the QA log
directory so the dashboard/CLI/OpenCode can observe verification progress
without shell access.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from xgpt_os.api.routes._router import router
from xgpt_os.core.qa_gates import GateStreamService, is_valid_run_id
from xgpt_os.security import require_session


def _validated_run_id(run_id: str | None) -> str | None:
    if run_id is None or run_id == "":
        return None
    if not is_valid_run_id(run_id):
        raise HTTPException(
            status_code=400,
            detail="شناسهٔ اجرای گیت نامعتبر است.",
        )
    return run_id


def _service(request: Request) -> GateStreamService:
    return GateStreamService(request.app.state.settings.data_dir)


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/qa/gates", dependencies=[Depends(require_session)])
def qa_gates(request: Request, run_id: str | None = None) -> dict[str, Any]:
    """Return the parsed state of the latest (or selected) gate run."""

    return _service(request).public_snapshot(run_id=_validated_run_id(run_id))


@router.get("/qa/gates/stream", dependencies=[Depends(require_session)])
async def qa_gates_stream(
    request: Request,
    run_id: str | None = None,
    max_seconds: int = 30,
    interval: float = 0.5,
) -> StreamingResponse:
    """Bounded SSE stream; emits only when the snapshot changes.

    The stream closes after ``max_seconds`` (clamped to 1..60) or when the
    selected run reaches a terminal state, so a mobile WebView or CLI can
    reconnect safely without leaking an unbounded request.
    """

    selected = _validated_run_id(run_id)
    duration = max(1, min(60, int(max_seconds)))
    period = max(0.1, min(5.0, float(interval)))

    async def events() -> AsyncIterator[str]:
        service = _service(request)
        deadline = time.monotonic() + duration
        last_signature: str | None = None
        last_ping = time.monotonic()
        while True:
            if await request.is_disconnected():
                return
            snapshot = service.public_snapshot(run_id=selected)
            signature = json.dumps(
                {key: value for key, value in snapshot.items() if key != "generated_at"},
                ensure_ascii=False,
                sort_keys=True,
            )
            if signature != last_signature:
                yield _sse("snapshot", snapshot)
                last_signature = signature
                if snapshot.get("run_id") is not None and not snapshot.get("active"):
                    if snapshot.get("overall") not in {"RUNNING"}:
                        yield _sse(
                            "end",
                            {
                                "run_id": snapshot.get("run_id"),
                                "overall": snapshot.get("overall"),
                            },
                        )
                        return
            now = time.monotonic()
            if now >= deadline:
                yield _sse(
                    "end",
                    {
                        "run_id": snapshot.get("run_id"),
                        "overall": snapshot.get("overall"),
                    },
                )
                return
            if now - last_ping >= 15:
                yield ": keep-alive\n\n"
                last_ping = now
            await asyncio.sleep(period)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
