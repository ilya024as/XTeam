"""API routes package — the single ``/api/v1`` router and its domains.

Move-only split (D2) of the former single ``routes.py``: the router
lives in ``_router.py``, each domain module registers its routes on
import, and shared ownership helpers live in ``_common``. Importing
this package registers every route, so ``app.py``'s
``from xgpt_os.api.routes import router`` is unchanged.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, Request

from xgpt_os.api.routes import (
    _common,
    auth,
    brain,
    build,
    capabilities,
    conversations,
    git_sync,
    local_bridge,
    memory,
    missions,
    models,
    permissions,
    qa,
    shell,
    system,
)
from xgpt_os.api.routes._router import router
from xgpt_os.security import require_session

__all__ = [
    _common,
    auth,
    brain,
    build,
    capabilities,
    conversations,
    git_sync,
    local_bridge,
    memory,
    missions,
    models,
    permissions,
    qa,
    router,
    shell,
    system,
]

# View integrity: every navigation tab must be backed by a real endpoint and,
# where it promises an action, by a registered gateway action. This is a
# read-only audit surface; it never hides or deletes a view.
_VIEW_SPECS: dict[str, dict[str, Any]] = {
    "overview": {"label": "فضای کار", "endpoints": ("/api/v1/workspace", "/api/v1/health", "/api/v1/dashboard/health"), "actions": ()},
    "assistant": {"label": "دستیار", "endpoints": ("/api/v1/conversations/current", "/api/v1/assistant/plan"), "actions": ("conversation.",)},
    "missions": {"label": "وظایف", "endpoints": ("/api/v1/missions", "/api/v1/missions/{mission_id}/events", "/api/v1/missions/{mission_id}/telemetry"), "actions": ("mission.",)},
    "capabilities": {"label": "دستگاه", "endpoints": ("/api/v1/capabilities", "/api/v1/device/providers"), "actions": ("device.", "shizuku.", "termux.")},
    "project": {"label": "پروژه", "endpoints": ("/api/v1/project", "/api/v1/shell/workspace"), "actions": ("workspace.",)},
    "gateway": {"label": "مدل و اتصال", "endpoints": ("/api/v1/models", "/api/v1/gateway"), "actions": ("provider.",)},
    "brain": {"label": "دانش پروژه", "endpoints": ("/api/v1/brain", "/api/v1/brain/graph"), "actions": ("memory.",)},
    "engineering": {"label": "مهندسی خودسازمانده", "endpoints": ("/api/v1/engineering", "/api/v1/selfcheck", "/api/v1/agents/team", "/api/v1/agents/team/plan", "/api/v1/repository/intel"), "actions": ()},
    "terminal": {"label": "ترمینال پیشرفته", "endpoints": ("/api/v1/terminal", "/api/v1/shell/sessions"), "actions": ("terminal.", "shell.")},
    "environment": {"label": "محیط اجرا", "endpoints": ("/api/v1/environment", "/api/v1/runtime"), "actions": ("environment.",)},
    "studio": {"label": "استودیو طراحی", "endpoints": ("/api/v1/ui-audit",), "actions": ()},
    "tools": {"label": "ابزارها", "endpoints": ("/api/v1/tools", "/api/v1/actions"), "actions": ()},
    "system": {"label": "سلامت سیستم", "endpoints": ("/api/v1/system", "/api/v1/diagnostics"), "actions": ()},
    "settings": {"label": "تنظیمات", "endpoints": ("/api/v1/auth/status", "/api/v1/permissions"), "actions": ("permission.",)},
}

@router.get("/views/integrity", dependencies=[Depends(require_session)])
def views_integrity(request: Request) -> dict[str, Any]:
    """Report which navigation views are backed by real API and gateway code."""

    # FastAPI/Starlette expose the registered API surface most reliably via
    # OpenAPI; app.routes can differ in shape between versions.
    paths = {
        str(path)
        for path in request.app.openapi().get("paths", {})
        if str(path).startswith("/api/v1")
    }
    actions = set(request.app.state.unified_gateway.execution.actions)
    rows: list[dict[str, Any]] = []
    for view_id, spec in _VIEW_SPECS.items():
        found = [path for path in spec["endpoints"] if path in paths]
        matched = [action for action in actions if action.startswith(tuple(spec["actions"]))] if spec["actions"] else []
        if not found:
            status = "DEMO"
        elif (spec["actions"] and not matched) or view_id == "studio":
            status = "READ_ONLY"
        else:
            status = "WORKING"
        rows.append({
            "id": view_id,
            "label": spec["label"],
            "status": status,
            "endpoints": list(found),
            "missing_endpoints": [path for path in spec["endpoints"] if path not in paths],
            "actions": sorted(matched)[:12],
            "action_count": len(matched),
        })
    return {
        "views": rows,
        "summary": {
            "total": len(rows),
            "working": sum(1 for row in rows if row["status"] == "WORKING"),
            "read_only": sum(1 for row in rows if row["status"] == "READ_ONLY"),
            "demo": sum(1 for row in rows if row["status"] == "DEMO"),
        },
    }
