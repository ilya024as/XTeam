"""Trusted local device: code-free re-entry without a weakened boundary.

The owner asked for a dashboard that stays logged in on their own device.
The contract these tests pin down:

* a credential is issued only by a login that already proved ownership
  (pairing code or launcher handoff) and is stored hashed, mode 0600;
* it re-mints the same short-lived session — it never authenticates alone,
  never skips CSRF, never revives an explicit logout;
* without it, the pairing code is exactly as required as before.
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN

from xgpt_os.security import (
    SESSION_COOKIE,
    TRUSTED_COOKIE,
    TRUSTED_TTL_SECONDS,
    issue_handoff_token,
    secret_hash,
)


def _expire_session(client: Any) -> str:
    """Push the client's live session one second into the past; return it."""

    token = client.cookies.get(SESSION_COOKIE)
    assert token
    with client.app.state.database.connect() as db:
        db.execute(
            "UPDATE sessions SET expires_at=? WHERE token_hash=?",
            ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), secret_hash(token)),
        )
    return token


def _trusted_store(client: Any) -> Path:
    return client.app.state.settings.data_dir / "trusted-devices.json"


def test_pairing_issues_a_private_hashed_device_credential(
    client: Any, authenticated: Any
) -> None:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text

    cookies = [
        value for value in response.headers.get_list("set-cookie")
        if value.startswith(f"{TRUSTED_COOKIE}=")
    ]
    assert len(cookies) == 1, "pairing must issue exactly one device credential"
    cookie = cookies[0]
    assert "HttpOnly" in cookie
    assert "Path=/api/v1" in cookie
    assert f"Max-Age={TRUSTED_TTL_SECONDS}" in cookie
    raw = cookie.split("=", 1)[1].split(";", 1)[0]
    assert raw and len(raw) >= 32

    store = _trusted_store(client)
    assert store.exists()
    assert store.stat().st_mode & 0o777 == 0o600
    text = store.read_text(encoding="utf-8")
    assert raw not in text, "the raw credential must never touch the disk"
    assert secret_hash(raw) in text
    payload = json.loads(text)
    assert len(payload["devices"]) == 1
    assert payload["devices"][0]["token_hash"] == secret_hash(raw)


def test_expired_session_re_enters_without_a_code(client: Any, authenticated: Any) -> None:
    """The whole point: a closed-and-reopened device never types a code."""

    authenticated()
    old_token = _expire_session(client)

    status = client.get("/api/v1/auth/status")
    assert status.status_code == 200
    assert status.json()["authenticated"] is True
    reentered = client.cookies.get("xgpt_session")
    assert reentered and reentered != old_token, "a fresh session was minted"

    # The protected API answers too, and the dead session stays dead.
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 200
    with client.app.state.database.connect() as db:
        row = db.execute(
            "SELECT * FROM sessions WHERE token_hash=?", (secret_hash(old_token),)
        ).fetchone()
    assert row is None or row["revoked_at"] is not None

    # The re-entry is auditable, not silent.
    events = [
        item
        for item in client.app.state.database.list_audit(50)
        if item["action"] == "auth.trusted"
    ]
    assert events and events[0]["decision"] == "ALLOW"


def test_handoff_login_also_earns_code_free_reentry(client: Any) -> None:
    token = issue_handoff_token(client.app.state.settings.data_dir)
    paired = client.post(
        "/api/v1/auth/handoff",
        headers={"Origin": TEST_ORIGIN},
        json={"token": token},
    )
    assert paired.status_code == 200, paired.text
    assert any(
        value.startswith(f"{TRUSTED_COOKIE}=")
        for value in paired.headers.get_list("set-cookie")
    )

    # Simulate the next app launch: the browser kept the device credential
    # but the short-lived session cookie is gone.
    client.cookies.delete("xgpt_session")
    status = client.get("/api/v1/auth/status")
    assert status.json()["authenticated"] is True
    assert client.cookies.get("xgpt_session")


def test_repeated_handoffs_refresh_one_device_entry_not_many(client: Any) -> None:
    """`Xgpt open` hands off on every launch; that must not churn the list.

    The bounded store exists so a second device (the capsule, which never
    gets a handoff after install) cannot be evicted by one browser opening
    the dashboard over and over.
    """

    data_dir = client.app.state.settings.data_dir
    store = _trusted_store(client)

    def open_dashboard() -> str:
        token = issue_handoff_token(data_dir)
        response = client.post(
            "/api/v1/auth/handoff",
            headers={"Origin": TEST_ORIGIN},
            json={"token": token},
        )
        assert response.status_code == 200, response.text
        device = client.cookies.get(TRUSTED_COOKIE)
        assert device
        return device

    first = open_dashboard()
    payload = json.loads(store.read_text(encoding="utf-8"))
    assert len(payload["devices"]) == 1

    second = open_dashboard()
    assert second == first, "the same browser must keep its own credential"
    payload = json.loads(store.read_text(encoding="utf-8"))
    assert len(payload["devices"]) == 1, "a repeat launch created a second entry"
    # The session is still fresh every time — only the device entry is reused.
    assert client.cookies.get("xgpt_session")

    # A device with no credential still earns a brand new entry.
    client.cookies.delete(TRUSTED_COOKIE)
    third = open_dashboard()
    assert third != first
    payload = json.loads(store.read_text(encoding="utf-8"))
    assert len(payload["devices"]) == 2


def test_without_the_credential_the_pairing_code_is_still_required(
    client: Any, authenticated: Any
) -> None:
    """Removing the credential restores the exact pre-change behaviour."""

    authenticated()
    _expire_session(client)
    client.cookies.delete(TRUSTED_COOKIE)

    assert client.get("/api/v1/auth/status").json()["authenticated"] is False
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 401

    # And a device with no cookies at all still has to pair.
    for cookie in list(client.cookies.jar):
        client.cookies.delete(cookie.name, domain=cookie.domain, path=cookie.path)
    assert client.get("/api/v1/auth/status").json()["authenticated"] is False
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 401


def test_logout_revokes_the_credential_it_presented(
    client: Any, authenticated: Any
) -> None:
    """A sign-out that left automatic login alive would be a lie."""

    headers = authenticated()
    device = client.cookies.get(TRUSTED_COOKIE)
    assert device

    logout = client.post("/api/v1/auth/logout", headers=headers)
    assert logout.status_code == 200
    assert client.cookies.get(TRUSTED_COOKIE) is None
    assert client.cookies.get("xgpt_session") is None

    # Even a client that kept the old cookie out-of-band cannot come back.
    client.cookies.set(TRUSTED_COOKIE, device)
    assert client.get("/api/v1/auth/status").json()["authenticated"] is False
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 401
    store = _trusted_store(client)
    if store.exists():
        assert secret_hash(device) not in store.read_text(encoding="utf-8")


def test_writes_still_need_a_matching_csrf_pair(
    client: Any, authenticated: Any
) -> None:
    """Auto-entry never becomes a CSRF bypass for a state-changing request."""

    authenticated()
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    _expire_session(client)

    # Same device credential, but no double-submit header on a write:
    # the upgrade refuses and the ordinary rejection stands.
    denied = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": TEST_ORIGIN},
        json={},
    )
    assert denied.status_code == 401

    # With the matching pair the same write re-enters and succeeds — and the
    # session it mints is the one the CSRF check validated.
    allowed = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
        json={},
    )
    assert allowed.status_code == 200
    assert client.get("/api/v1/auth/status").json()["authenticated"] is False


def test_device_store_is_capped_hash_only_and_fails_closed(tmp_path: Path) -> None:
    from xgpt_os.security import (
        TRUSTED_MAX_DEVICES,
        issue_trusted_device,
        match_trusted_device,
        revoke_trusted_device,
        trusted_devices_path,
    )

    data_dir = tmp_path / "state"
    first = issue_trusted_device(data_dir)
    assert match_trusted_device(data_dir, first) == secret_hash(first)
    assert match_trusted_device(data_dir, "not-a-device") is None
    assert match_trusted_device(data_dir, None) is None

    # A corrupt store never authenticates anyone (fail closed to the code).
    store = trusted_devices_path(data_dir)
    store.write_text("{not json", encoding="utf-8")
    assert match_trusted_device(data_dir, first) is None

    # Bounded number of devices: the newest credentials survive.
    store.unlink(missing_ok=True)
    issued = [issue_trusted_device(data_dir) for _ in range(TRUSTED_MAX_DEVICES + 3)]
    payload = json.loads(store.read_text(encoding="utf-8"))
    assert len(payload["devices"]) == TRUSTED_MAX_DEVICES
    assert secret_hash(issued[-1]) in [d["token_hash"] for d in payload["devices"]]
    assert secret_hash(issued[0]) not in [d["token_hash"] for d in payload["devices"]]
    assert store.stat().st_mode & 0o777 == 0o600

    # Expiry is real: a spent credential slides no further.
    store.write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "token_hash": secret_hash("spent"),
                        "created_at": (datetime.now(UTC) - timedelta(days=400)).isoformat(),
                        "last_used_at": (datetime.now(UTC) - timedelta(days=400)).isoformat(),
                        "expires_at": (
                            datetime.now(UTC) + timedelta(days=10)
                        ).isoformat(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert match_trusted_device(data_dir, "spent") is None
    assert json.loads(store.read_text(encoding="utf-8"))["devices"] == []

    # Logout removes exactly the credential it was given.
    other = issue_trusted_device(data_dir)
    victim = secrets.token_urlsafe(32)
    assert revoke_trusted_device(data_dir, victim) is False
    assert revoke_trusted_device(data_dir, other) is True
    assert match_trusted_device(data_dir, other) is None
