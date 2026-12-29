"""Git synchronization configuration and test routes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import (
    Depends,
    HTTPException,
    Request,
)

from xgpt_os import update_engine
from xgpt_os.api.routes._router import router
from xgpt_os.core import git_sync
from xgpt_os.schemas import GitSyncConfigureRequest
from xgpt_os.security import require_session


@router.get("/update/git-sync", dependencies=[Depends(require_session)])
def get_git_sync(request: Request) -> dict[str, Any]:
    # Same envelope as POST and DELETE. The dashboard client types this as
    # `{ git_sync: … }`; returning the bare object made the Settings panel read
    # `r.git_sync.username` off `undefined`, so a configured repository was
    # shown as "needs setup" together with a misleading failure toast.
    return {"git_sync": git_sync.status(request.app.state.settings.data_dir)}


@router.post("/update/git-sync", dependencies=[Depends(require_session)])
def configure_git_sync(body: GitSyncConfigureRequest, request: Request) -> dict[str, Any]:
    try:
        status = git_sync.save(
            request.app.state.settings.data_dir,
            token=body.token,
            username=body.username,
            enabled=body.enabled,
        )
    except git_sync.GitSyncError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    request.app.state.database.add_audit("user", "update.git_sync.configure", "ALLOW", {"configured": status["configured"], "enabled": status["enabled"]})
    return {"git_sync": status}


@router.delete("/update/git-sync", dependencies=[Depends(require_session)])
def clear_git_sync(request: Request) -> dict[str, Any]:
    status = git_sync.clear(request.app.state.settings.data_dir)
    request.app.state.database.add_audit("user", "update.git_sync.clear", "ALLOW", {"configured": False})
    return {"git_sync": status}


@router.post("/update/git-sync/test", dependencies=[Depends(require_session)])
def test_git_sync(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    # Settings intentionally has no repo_root field: the canonical checkout is
    # derived from this module's location, and the branch from the one update
    # engine (with the same env override the CLI honours).
    repo_root = Path(__file__).resolve().parents[3]
    branch = os.getenv("XGPT_UPDATE_BRANCH", "").strip() or update_engine.CANONICAL_BRANCH
    result = git_sync.test_connection(settings.data_dir, repo_root, remote="origin", branch=branch)
    request.app.state.database.add_audit("user", "update.git_sync.test", "ALLOW" if result.get("ok") else "DENY", {"ok": bool(result.get("ok"))})
    return result
