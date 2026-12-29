"""Read-only Build Center routes for the Android capsule (Mission 22)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request

from xgpt_os.api.routes._router import router
from xgpt_os.schemas import BuildVerifyRequest
from xgpt_os.security import require_session


def _center(request: Request) -> Any:
    center = getattr(request.app.state, "build_center", None)
    if center is None:
        raise HTTPException(status_code=503, detail="build center unavailable")
    return center


@router.get("/build-center", dependencies=[Depends(require_session)])
def build_center_snapshot(request: Request) -> dict[str, Any]:
    """Inventory toolchain, versions and APK artifacts; never builds/installs."""

    return _center(request).snapshot()


@router.post("/build-center/verify", dependencies=[Depends(require_session)])
async def build_center_verify(
    request: Request,
    body: BuildVerifyRequest | None = None,
) -> dict[str, Any]:
    """Run the existing read-only APK verifier on one allowlisted artifact."""

    center = _center(request)
    artifact = body.artifact if body is not None else None
    try:
        return await center.verify_artifact(artifact)
    except ValueError as invalid:
        raise HTTPException(status_code=404, detail=str(invalid)) from invalid
