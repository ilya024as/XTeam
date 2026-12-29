from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.config import Settings
from xgpt_os.database import Database
from xgpt_os.security import (
    HANDOFF_FILENAME,
    SESSION_RENEW_ABSOLUTE_CAP_SECONDS,
    PairingService,
    consume_handoff_token,
    issue_handoff_token,
    maybe_renew_session,
    mint_pairing_code,
    read_live_pairing_code,
    read_pairing_code,
    secret_hash,
)


def test_pairing_code_is_one_time_and_not_logged_or_returned(
    client: Any, authenticated: Any
) -> None:
    code_path = client.app.state.settings.data_dir / "pairing-code.json"
    assert code_path.exists()
    assert code_path.stat().st_mode & 0o777 == 0o600
    assert read_pairing_code(code_path) == PAIRING_CODE

    headers = {"Origin": TEST_ORIGIN}
    bad = client.post("/api/v1/auth/pair", headers=headers, json={"pairing_code": "not-the-code"})
    assert bad.status_code == 401
    assert "test-pairing-code" not in bad.text

    pair_headers = authenticated()
    assert client.get("/api/v1/auth/status").json()["authenticated"] is True
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 200
    assert (
        client.post(
            "/api/v1/auth/pair",
            headers=headers,
            json={"pairing_code": PAIRING_CODE},
        ).status_code
        == 401
    )
    assert not code_path.exists()

    logout = client.post("/api/v1/auth/logout", headers=pair_headers)
    assert logout.status_code == 200
    assert client.get("/api/v1/system").status_code == 401


def test_pairing_code_is_race_safe(tmp_path: Path) -> None:
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    service = PairingService(
        database,
        Settings(environment="test", data_dir=tmp_path / "state"),
        pairing_code=PAIRING_CODE,
    )
    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(service.issue_session, [PAIRING_CODE] * 12))
    assert sum(result is not None for result in results) == 1


def test_pairing_file_expiry_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "pairing.json"
    path.write_text(
        json.dumps(
            {
                "code": "no-longer-valid",
                "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    assert read_pairing_code(path) is None


def test_minted_pairing_code_is_private_live_and_one_time(tmp_path: Path) -> None:
    path = tmp_path / "pairing-code.json"
    code, expires_at = mint_pairing_code(path, 1800)
    assert expires_at > datetime.now(UTC)
    assert path.stat().st_mode & 0o777 == 0o600
    assert read_live_pairing_code(path) == (code, expires_at)


def test_long_lived_runtime_adopts_a_code_minted_after_boot(tmp_path: Path) -> None:
    state = tmp_path / "state"
    path = state / "pairing-code.json"
    database = Database(state / "xgpt.sqlite3")
    service = PairingService(
        database,
        Settings(environment="test", data_dir=state),
        pairing_code_path=path,
    )
    # Simulate a Runtime that booted hours ago: its in-memory code is dead.
    service._expires_at = datetime.now(UTC) - timedelta(seconds=1)

    fresh, _ = mint_pairing_code(path, 1800)
    issued = service.issue_session(fresh)
    assert issued is not None
    # Redeemed codes are burned: the file is gone and the code cannot be reused.
    assert not path.exists()
    assert service.issue_session(fresh) is None


def test_minting_a_code_replaces_the_live_boot_code(tmp_path: Path) -> None:
    state = tmp_path / "state"
    path = state / "pairing-code.json"
    database = Database(state / "xgpt.sqlite3")
    service = PairingService(
        database,
        Settings(environment="test", data_dir=state),
        pairing_code_path=path,
    )
    boot_code = service.pairing_code

    fresh, _ = mint_pairing_code(path, 1800)
    assert fresh != boot_code
    assert service.issue_session(boot_code) is None
    # The minted code is still redeemable because the failed attempt above
    # (against the replaced boot code) did not burn the pairing window.
    assert service.issue_session(fresh) is not None


def test_repairing_after_redeem_needs_a_fresh_minted_code(tmp_path: Path) -> None:
    state = tmp_path / "state"
    path = state / "pairing-code.json"
    service = PairingService(
        Database(state / "xgpt.sqlite3"),
        Settings(environment="test", data_dir=state),
        pairing_code_path=path,
    )
    first = service.pairing_code
    assert service.issue_session(first) is not None
    assert not path.exists()
    # The redeemed code stays burned even though the service is still running.
    assert service.issue_session(first) is None
    fresh, _ = mint_pairing_code(path, 1800)
    assert service.issue_session(fresh) is not None


def test_expired_stored_code_cannot_revive_a_dead_pairing_window(tmp_path: Path) -> None:
    state = tmp_path / "state"
    path = state / "pairing-code.json"
    database = Database(state / "xgpt.sqlite3")
    service = PairingService(
        database,
        Settings(environment="test", data_dir=state),
        pairing_code="boot-code-not-matching",
    )
    service._expires_at = datetime.now(UTC) - timedelta(seconds=1)
    path.write_text(
        json.dumps(
            {
                "code": "expired-file-code",
                "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    assert service.issue_session("expired-file-code") is None


def test_session_cookie_is_http_only_and_csrf_is_bound(client: Any, authenticated: Any) -> None:
    headers = authenticated()
    cookie_header = client.cookies.get("xgpt_session")
    csrf_cookie = client.cookies.get("xgpt_csrf")
    assert cookie_header and csrf_cookie

    bad_csrf = client.post(
        "/api/v1/memory",
        headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": "wrong"},
        json={"title": "x", "content": "y", "category": "note", "tags": []},
    )
    assert bad_csrf.status_code == 403

    valid = client.post(
        "/api/v1/memory",
        headers=headers,
        json={"title": "x", "content": "y", "category": "note", "tags": []},
    )
    assert valid.status_code == 201
    session_row = client.app.state.database.get_session(secret_hash(cookie_header))
    assert session_row is not None
    assert session_row["csrf_hash"] == secret_hash(csrf_cookie)


def test_csrf_origin_and_host_checks_are_strict(client: Any) -> None:
    evil_origin = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert evil_origin.status_code == 403

    malformed_host = client.get("/api/v1/health", headers={"Host": "localhost@127.0.0.1"})
    assert malformed_host.status_code == 421


def test_request_size_and_rate_limits(app_factory: Any) -> None:
    app = app_factory(settings={"max_request_bytes": 256, "rate_limit_per_minute": 2})
    with TestClient(app) as client:
        too_large = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            content=b"{" + b"x" * 400 + b"}",
        )
        assert too_large.status_code == 413

        first = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "invalid-pairing-code"},
        )
        assert first.status_code == 401
        second = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": PAIRING_CODE},
        )
        assert second.status_code == 429


def test_preview_origin_is_opt_in_and_dev_only(app_factory: Any) -> None:
    preview_origin = "https://5173-sandbox-123.e2b.app"
    # The startup device probe is a real Termux/Shizuku check; this test is
    # about the origin policy, so it disables that enhancement explicitly.
    base = {"startup_capability_probe": False}
    disabled = app_factory(
        settings={**base, "environment": "development", "allow_preview_origin": False}
    )
    with TestClient(disabled, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health", headers={"Origin": preview_origin}).status_code == 403

    enabled = app_factory(
        settings={**base, "environment": "development", "allow_preview_origin": True}
    )
    with TestClient(enabled, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health", headers={"Origin": preview_origin}).status_code == 200

    production = app_factory(
        settings={**base, "environment": "production", "allow_preview_origin": True}
    )
    with TestClient(production, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health", headers={"Origin": preview_origin}).status_code == 403


def test_launcher_handoff_token_signs_in_once_without_a_pairing_code(client: Any) -> None:
    data_dir = client.app.state.settings.data_dir
    token = issue_handoff_token(data_dir)
    token_path = data_dir / HANDOFF_FILENAME
    assert token_path.exists()
    assert token_path.stat().st_mode & 0o777 == 0o600

    response = client.post(
        "/api/v1/auth/handoff",
        headers={"Origin": TEST_ORIGIN},
        json={"token": token},
    )
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    assert client.get("/api/v1/auth/status").json()["authenticated"] is True
    assert not token_path.exists()

    replay = client.post(
        "/api/v1/auth/handoff",
        headers={"Origin": TEST_ORIGIN},
        json={"token": token},
    )
    assert replay.status_code == 401
    assert token not in replay.text


def test_invalid_handoff_guess_does_not_burn_the_real_token(client: Any) -> None:
    data_dir = client.app.state.settings.data_dir
    token = issue_handoff_token(data_dir)
    token_path = data_dir / HANDOFF_FILENAME

    assert (
        client.post(
            "/api/v1/auth/handoff",
            headers={"Origin": TEST_ORIGIN},
            json={"token": "x" * 40},
        ).status_code
        == 401
    )
    assert token_path.exists()
    assert consume_handoff_token(data_dir, token) is True
    assert not token_path.exists()


def test_expired_handoff_token_is_deleted_and_rejected(client: Any) -> None:
    data_dir = client.app.state.settings.data_dir
    path = data_dir / HANDOFF_FILENAME
    path.write_text(
        json.dumps(
            {
                "digest": secret_hash("expired-handoff-token"),
                "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    response = client.post(
        "/api/v1/auth/handoff",
        headers={"Origin": TEST_ORIGIN},
        json={"token": "expired-handoff-token"},
    )
    assert response.status_code == 401
    assert not path.exists()


# --------------------------------------------------------------------------
# Restarting the runtime must not invalidate a code the owner already copied.
# The file is deleted on successful redemption, so a live file is proof that
# the code was never used.
# --------------------------------------------------------------------------
def _service(tmp_path: Path, *, code: str | None = None) -> PairingService:
    return PairingService(
        Database(tmp_path / "state" / "xgpt.sqlite3"),
        Settings(environment="test", data_dir=tmp_path / "state"),
        pairing_code=code,
        pairing_code_path=tmp_path / "state" / "pairing-code.json",
    )


def test_live_pairing_code_survives_a_restart(tmp_path: Path) -> None:
    first = _service(tmp_path)
    second = _service(tmp_path)
    assert second.pairing_code == first.pairing_code
    assert second._expires_at == first._expires_at


def test_expired_pairing_file_is_replaced_on_start(tmp_path: Path) -> None:
    path = tmp_path / "state" / "pairing-code.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "code": "stale-code",
                "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    service = _service(tmp_path)
    assert service.pairing_code != "stale-code"
    assert read_pairing_code(path) == service.pairing_code


def test_redeemed_pairing_code_is_never_revived(tmp_path: Path) -> None:
    first = _service(tmp_path)
    assert first.issue_session(first.pairing_code) is not None
    second = _service(tmp_path)
    assert second.pairing_code != first.pairing_code
    assert second.issue_session(first.pairing_code) is None


def test_explicit_pairing_code_overrides_the_file(tmp_path: Path) -> None:
    _service(tmp_path)
    explicit = _service(tmp_path, code="explicit-test-code")
    assert explicit.pairing_code == "explicit-test-code"


def _set_session_times(database: Database, token_hash: str, *, created: str, expires: str) -> None:
    with database.connect() as db:
        db.execute(
            "UPDATE sessions SET created_at=?, expires_at=? WHERE token_hash=?",
            (created, expires, token_hash),
        )


def test_paired_session_renews_silently_with_same_owner(client: Any, authenticated: Any) -> None:
    """Code-free re-entry keeps the exact session identity and ownership."""
    headers = authenticated()
    token = client.cookies.get("xgpt_session")
    assert token
    digest = secret_hash(token)
    db: Database = client.app.state.database
    original = db.get_session(digest)
    assert original is not None
    old_expires = original["expires_at"]
    old_csrf = original["csrf_hash"]
    old_conversation = original["active_conversation_id"]
    now = datetime.now(UTC)
    _set_session_times(
        db,
        digest,
        created=(now - timedelta(hours=5)).isoformat(),
        expires=(now + timedelta(minutes=5)).isoformat(),
    )

    response = client.get("/api/v1/auth/status", headers=headers)
    assert response.status_code == 200
    renewed = db.get_session(digest)
    assert renewed is not None
    assert renewed["expires_at"] > old_expires
    assert renewed["csrf_hash"] == old_csrf
    assert renewed["active_conversation_id"] == old_conversation
    assert client.cookies.get("xgpt_session") == token


def test_session_renewal_is_hard_capped_and_expiry_still_wins(
    client: Any, authenticated: Any
) -> None:
    authenticated()
    token = client.cookies.get("xgpt_session")
    assert token
    digest = secret_hash(token)
    db: Database = client.app.state.database
    now = datetime.now(UTC)

    # Beyond the absolute 7-day cap: no renewal even though the session is live.
    old_cap = (now - timedelta(days=8)).isoformat()
    near_expiry = (now + timedelta(minutes=5)).isoformat()
    _set_session_times(db, digest, created=old_cap, expires=near_expiry)
    assert client.get("/api/v1/auth/status").status_code == 200
    assert db.get_session(digest) is not None
    assert db.get_session(digest)["expires_at"] == near_expiry

    # A genuinely expired session is still revoked by the real auth
    # dependency (not merely reported unauthenticated by /auth/status):
    # expiry wins for THAT session — no renewal, the row is gone — and a
    # device without its credential still gets the ordinary 401.
    _set_session_times(
        db,
        digest,
        created=now.isoformat(),
        expires=(now - timedelta(seconds=1)).isoformat(),
    )
    device = client.cookies.get("xgpt_trusted")
    assert device, "pairing must have issued the device credential"
    client.cookies.delete("xgpt_trusted")
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 401
    assert db.get_session(digest) is None

    # The same device, credential intact, re-enters without a code — as a
    # NEW session. The expired row stays revoked: automatic re-entry mints a
    # fresh session instead of resurrecting a dead one.
    client.cookies.set(
        "xgpt_trusted", device
    )
    reentry = client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN})
    assert reentry.status_code == 200
    reentered = client.cookies.get("xgpt_session")
    assert reentered and reentered != token
    assert db.get_session(secret_hash(reentered)) is not None
    assert db.get_session(digest) is None


def test_concurrent_handoff_attempts_cannot_spend_the_same_token(tmp_path: Path) -> None:
    """One single-use token, one winner — even when callers race.

    The old implementation validated the file and only then unlinked it, so two
    requests could both pass validation before either removed it (TOCTOU). The
    token is now claimed with one atomic rename, so a loser sees ENOENT.
    """
    token = issue_handoff_token(tmp_path)
    workers = 8
    barrier = threading.Barrier(workers)
    results: list[bool] = []
    lock = threading.Lock()

    def attempt() -> None:
        barrier.wait()
        outcome = consume_handoff_token(tmp_path, token)
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=attempt) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive(), "a handoff claim blocked instead of failing fast"

    assert results.count(True) == 1, results
    assert results.count(False) == workers - 1
    # No claimed leftovers next to the token file.
    leftovers = [p for p in tmp_path.iterdir() if p.name.endswith(".claim")]
    assert leftovers == []


def test_wrong_handoff_guess_restores_the_pending_token_file(tmp_path: Path) -> None:
    """The atomic claim must not turn a typo into a burned handoff."""
    token = issue_handoff_token(tmp_path)
    path = tmp_path / HANDOFF_FILENAME
    assert consume_handoff_token(tmp_path, "x" * 43) is False
    assert path.exists(), "a wrong guess destroyed the pending token file"
    assert path.stat().st_mode & 0o777 == 0o600
    assert consume_handoff_token(tmp_path, token) is True
    assert not path.exists()
    assert [p for p in tmp_path.iterdir() if p.name.endswith(".claim")] == []


def test_renewal_is_clamped_to_created_plus_the_absolute_cap(tmp_path: Path) -> None:
    """A long TTL must not push a session past the absolute age cap.

    With the default 8 h TTL the renewal gate alone keeps sessions far from the
    7-day cap, so the defect was invisible. With a 7-day TTL a session created
    6 d 23 h ago still passes the gate, and the old code set
    ``expires_at = now + ttl`` — one hour past ``created + cap``.
    """
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "state",
        session_ttl_seconds=SESSION_RENEW_ABSOLUTE_CAP_SECONDS,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=settings))
    )
    token_digest = secret_hash("renew-cap-probe")
    now = datetime.now(UTC)
    created = now - timedelta(seconds=SESSION_RENEW_ABSOLUTE_CAP_SECONDS - 3600)
    expires = now + timedelta(minutes=30)
    database.create_session(token_digest, secret_hash("csrf"), expires.isoformat())
    _set_session_times(
        database,
        token_digest,
        created=created.isoformat(),
        expires=expires.isoformat(),
    )

    row = database.get_session(token_digest)
    assert row is not None
    returned = maybe_renew_session(request, database, row, token_digest)

    renewed = datetime.fromisoformat(returned)
    newest = datetime.fromisoformat(database.get_session(token_digest)["expires_at"])
    cap_at = created + timedelta(seconds=SESSION_RENEW_ABSOLUTE_CAP_SECONDS)
    assert newest == renewed
    assert renewed > now, "the session was not extended at all"
    assert renewed <= cap_at + timedelta(seconds=2), (
        f"renewal {renewed.isoformat()} outlived the cap {cap_at.isoformat()}"
    )

