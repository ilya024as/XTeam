"""Session pairing, handoff and logout routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import (
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)

from xgpt_os import security as auth_security
from xgpt_os.api.routes._router import router
from xgpt_os.database import Database
from xgpt_os.schemas import AuthHandoffRequest, AuthPairRequest, AuthStatus
from xgpt_os.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    TRUSTED_COOKIE,
    PairingService,
    consume_handoff_token,
    presented_trusted_token,
    require_session,
    revoke_trusted_device,
    secret_hash,
    set_session_cookies,
    trusted_device_upgrade,
)


@router.get("/auth/status", response_model=AuthStatus)
def auth_status(request: Request, response: Response) -> dict[str, Any]:
    database: Database = request.app.state.database
    token = request.cookies.get(SESSION_COOKIE)
    row = database.get_session(secret_hash(token)) if token else None
    if row is not None and datetime.fromisoformat(row["expires_at"]) <= datetime.now(UTC):
        # A dead session is revoked on sight, exactly as the API dependency
        # does it; automatic re-entry then mints a fresh one instead.
        database.revoke_session(secret_hash(token))
        row = None
    if row is None:
        # Absent, unknown or expired session: the device credential issued by
        # the pairing/handoff that already proved ownership re-mints the
        # short-lived session right here, on the boot request — no code and no
        # pairing screen. Without that credential this stays a plain 200 with
        # `authenticated: false`, exactly as before.
        upgraded = trusted_device_upgrade(request, response)
        if upgraded is not None:
            return {"authenticated": True, "expires_at": upgraded["expires_at"]}
        return {"authenticated": False, "expires_at": None}
    # A paired device re-enters without typing a code: renew the SAME live
    # session here (the boot flow calls /auth/status before showing pairing).
    # Ownership, CSRF and the hard age cap are unchanged.
    renewed = auth_security.maybe_renew_session(
        request, database, row, secret_hash(token)
    )
    expires_at = datetime.fromisoformat(
        renewed if renewed != row["expires_at"] else row["expires_at"]
    )
    return {"authenticated": True, "expires_at": expires_at.isoformat()}


@router.post("/auth/pair", status_code=status.HTTP_200_OK)
def pair(request: Request, body: AuthPairRequest, response: Response) -> dict[str, Any]:
    service: PairingService = request.app.state.pairing
    issued = service.issue_session(body.pairing_code)
    if issued is None:
        request.app.state.database.add_audit(
            "anonymous", "auth.pair", "DENY", {"reason": "invalid_or_expired_pairing_code"}
        )
        raise HTTPException(
            status_code=401, detail="Pairing code is invalid, expired, or already used"
        )
    expires_at = set_session_cookies(
        request,
        response,
        issued,
        # Re-pairing from an already-trusted browser refreshes its own entry
        # instead of minting another one (bounded device list).
        trusted_token=presented_trusted_token(request),
    )
    request.app.state.database.add_audit("user", "auth.pair", "ALLOW", {})
    return {"authenticated": True, "expires_at": expires_at}


@router.post("/auth/handoff", status_code=status.HTTP_200_OK)
def handoff(request: Request, body: AuthHandoffRequest, response: Response) -> dict[str, Any]:
    """Exchange a launcher-issued, single-use handoff token for a session.

    `Xgpt` writes a 0600 token file under the private state directory and opens
    `.../#handoff=<token>`. The fragment never reaches the HTTP server in a
    request line, and this endpoint burns the token after one successful use.
    """
    settings = request.app.state.settings
    if not consume_handoff_token(settings.data_dir, body.token):
        request.app.state.database.add_audit(
            "anonymous", "auth.handoff", "DENY", {"reason": "invalid_or_expired_handoff"}
        )
        raise HTTPException(
            status_code=401, detail="Handoff token is invalid, expired, or already used"
        )
    service: PairingService = request.app.state.pairing
    issued = service.issue_new_session()
    expires_at = set_session_cookies(
        request,
        response,
        issued,
        # Every `Xgpt open` hands off again: refresh the device's own entry
        # rather than burning a slot of the bounded list.
        trusted_token=presented_trusted_token(request),
    )
    request.app.state.database.add_audit("user", "auth.handoff", "ALLOW", {})
    return {"authenticated": True, "expires_at": expires_at}


@router.post("/auth/logout", dependencies=[Depends(require_session)])
def logout(request: Request, response: Response) -> dict[str, bool]:
    settings = request.app.state.settings
    token_hash = getattr(request.state, "session_token_hash", None)
    if token_hash:
        request.app.state.database.revoke_session(token_hash)
    # "خروج" must end the automatic login too, or it would be a lie: the
    # device credential presented with this request is revoked together with
    # the session it would have re-minted.
    revoke_trusted_device(
        settings.data_dir, request.cookies.get(TRUSTED_COOKIE)
    )
    response.delete_cookie(SESSION_COOKIE, path="/api/v1", samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", samesite="strict")
    response.delete_cookie(TRUSTED_COOKIE, path="/api/v1", samesite="strict")
    return {"authenticated": False}
