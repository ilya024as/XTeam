"""Contract tests for the ``Idempotency-Key`` middleware (spec C).

Two layers:

* raw-ASGI tests drive ``IdempotencyMiddleware`` directly against a tiny
  counting app, so replay/conflict/concurrency semantics are deterministic and
  independent of FastAPI;
* HTTP tests go through ``create_app`` to prove the contract holds for a real
  authenticated route (and that auth flows are deliberately *not* replayed).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.api import idempotency as idempotency_module
from xgpt_os.api.idempotency import (
    RETENTION,
    IdempotencyMiddleware,
    request_fingerprint,
    session_scope,
)
from xgpt_os.database import Database
from xgpt_os.security import issue_handoff_token

JWT_LIKE = (
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
    "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


class CountingApp:
    """ASGI stand-in for the route stack: counts calls, emits one response."""

    def __init__(
        self,
        *,
        status: int = 200,
        headers: Iterable[tuple[bytes, bytes]] = (),
        body: bytes = b'{"ok":true}',
        delay: float = 0.0,
        content_type: bytes = b"application/json",
    ) -> None:
        self.calls = 0
        self.status = status
        self.content_type = content_type
        self.headers = list(headers)
        self.body = body
        self.delay = delay

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.calls += 1
        while True:
            message = await receive()
            if message["type"] != "http.request" or not message.get("more_body"):
                break
        if self.delay:
            await asyncio.sleep(self.delay)
        await send(
            {
                "type": "http.response.start",
                "status": self.status,
                "headers": [(b"content-type", self.content_type), *self.headers],
            }
        )
        await send({"type": "http.response.body", "body": self.body})


async def drive(
    middleware: IdempotencyMiddleware,
    *,
    method: str = "POST",
    path: str = "/api/v1/things",
    headers: Iterable[tuple[bytes, bytes]] = (),
    body: bytes = b"{}",
) -> list[dict[str, Any]]:
    """Run one request through the middleware and return every message sent."""

    sent: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = [
        {"type": "http.request", "body": body, "more_body": False}
    ]

    async def receive() -> dict[str, Any]:
        if pending:
            return pending.pop(0)
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(dict(message))

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": list(headers),
        "client": ("127.0.0.1", 41111),
        "server": ("127.0.0.1", 41813),
        "scheme": "http",
    }
    await middleware(scope, receive, send)
    return sent


def status_of(sent: list[dict[str, Any]]) -> int:
    start = next(m for m in sent if m["type"] == "http.response.start")
    return int(start["status"])


def body_of(sent: list[dict[str, Any]]) -> bytes:
    return b"".join(
        m.get("body", b"") for m in sent if m["type"] == "http.response.body"
    )


def headers_of(sent: list[dict[str, Any]]) -> dict[bytes, bytes]:
    start = next(m for m in sent if m["type"] == "http.response.start")
    return {key.lower(): value for key, value in start.get("headers", [])}


def make_middleware(tmp_path: Path, inner: CountingApp) -> IdempotencyMiddleware:
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    return IdempotencyMiddleware(inner, database=database)


KEY = (b"idempotency-key", b"key-001")


# --- raw ASGI contract ----------------------------------------------------


def test_replay_returns_first_result_and_runs_once(tmp_path: Path) -> None:
    inner = CountingApp()
    mw = make_middleware(tmp_path, inner)

    first = asyncio.run(drive(mw, headers=[KEY]))
    second = asyncio.run(drive(mw, headers=[KEY]))

    assert inner.calls == 1, "the action must run exactly once"
    assert status_of(first) == 200
    assert status_of(second) == 200
    assert body_of(first) == body_of(second)
    assert headers_of(second)[b"idempotency-replayed"] == b"true"
    assert b"idempotency-replayed" not in headers_of(first)


def test_same_key_different_payload_is_409(tmp_path: Path) -> None:
    inner = CountingApp()
    mw = make_middleware(tmp_path, inner)

    asyncio.run(drive(mw, headers=[KEY], body=b'{"a":1}'))
    conflicting = asyncio.run(drive(mw, headers=[KEY], body=b'{"a":2}'))

    assert status_of(conflicting) == 409
    assert inner.calls == 1, "a conflicting replay must never re-run the action"


def test_missing_header_runs_every_time(tmp_path: Path) -> None:
    inner = CountingApp()
    mw = make_middleware(tmp_path, inner)

    asyncio.run(drive(mw))
    second = asyncio.run(drive(mw))

    assert inner.calls == 2
    assert b"idempotency-replayed" not in headers_of(second)


def test_error_responses_stay_retryable(tmp_path: Path) -> None:
    inner = CountingApp(status=403, body=b'{"detail":"denied"}')
    mw = make_middleware(tmp_path, inner)

    first = asyncio.run(drive(mw, headers=[KEY]))
    second = asyncio.run(drive(mw, headers=[KEY]))

    assert status_of(first) == 403
    assert status_of(second) == 403
    assert inner.calls == 2, "an error must not be cached against the key"
    assert b"idempotency-replayed" not in headers_of(second)


def test_server_errors_stay_retryable(tmp_path: Path) -> None:
    inner = CountingApp(status=500, body=b'{"detail":"boom"}')
    mw = make_middleware(tmp_path, inner)

    asyncio.run(drive(mw, headers=[KEY]))
    asyncio.run(drive(mw, headers=[KEY]))

    assert inner.calls == 2


def test_set_cookie_response_is_never_stored(tmp_path: Path) -> None:
    """A replayed auth response must be able to re-issue its own session."""

    inner = CountingApp(headers=[(b"set-cookie", b"xgpt_session=secret; HttpOnly")])
    mw = make_middleware(tmp_path, inner)

    first = asyncio.run(drive(mw, headers=[KEY]))
    second = asyncio.run(drive(mw, headers=[KEY]))

    assert inner.calls == 2, "cookie-bearing responses must not be replayed"
    assert b"idempotency-replayed" not in headers_of(first)
    assert b"idempotency-replayed" not in headers_of(second)


def test_sessions_cannot_replay_each_other(tmp_path: Path) -> None:
    inner = CountingApp()
    mw = make_middleware(tmp_path, inner)
    alice = [(b"cookie", b"xgpt_session=alice-token"), KEY]
    mallory = [(b"cookie", b"xgpt_session=mallory-token"), KEY]

    alice_first = asyncio.run(drive(mw, headers=alice))
    mallory_attempt = asyncio.run(drive(mw, headers=mallory))

    assert inner.calls == 2, "another session must get its own execution"
    assert status_of(mallory_attempt) != 409
    assert b"idempotency-replayed" not in headers_of(mallory_attempt)
    assert status_of(alice_first) == 200


def test_get_requests_are_untouched(tmp_path: Path) -> None:
    inner = CountingApp()
    mw = make_middleware(tmp_path, inner)

    asyncio.run(drive(mw, method="GET", headers=[KEY]))
    second = asyncio.run(drive(mw, method="GET", headers=[KEY]))

    assert inner.calls == 2
    assert b"idempotency-replayed" not in headers_of(second)


def test_streaming_response_is_not_buffered(tmp_path: Path) -> None:
    inner = CountingApp(content_type=b"text/event-stream", body=b"data: hi\n\n")
    mw = make_middleware(tmp_path, inner)

    asyncio.run(drive(mw, headers=[KEY]))
    second = asyncio.run(drive(mw, headers=[KEY]))

    assert inner.calls == 2, "a stream must never be replayed from storage"
    assert b"idempotency-replayed" not in headers_of(second)
    assert body_of(second) == b"data: hi\n\n"


def test_oversized_response_is_not_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(idempotency_module, "MAX_BUFFERED_BODY", 8)
    inner = CountingApp(body=b'{"padding":"more than eight bytes"}')
    mw = make_middleware(tmp_path, inner)

    first = asyncio.run(drive(mw, headers=[KEY]))
    second = asyncio.run(drive(mw, headers=[KEY]))

    assert status_of(first) == 200, "the oversized response must still be delivered"
    assert body_of(first) == body_of(second)
    assert inner.calls == 2
    assert b"idempotency-replayed" not in headers_of(second)


def test_invalid_keys_are_rejected_before_running(tmp_path: Path) -> None:
    inner = CountingApp()
    mw = make_middleware(tmp_path, inner)

    too_long = asyncio.run(drive(mw, headers=[(b"idempotency-key", b"k" * 201)]))
    with_space = asyncio.run(drive(mw, headers=[(b"idempotency-key", b"bad key")]))

    assert status_of(too_long) == 400
    assert status_of(with_space) == 400
    assert inner.calls == 0


def test_concurrent_duplicates_run_once(tmp_path: Path) -> None:
    inner = CountingApp(delay=0.05)
    mw = make_middleware(tmp_path, inner)

    async def scenario() -> list[list[dict[str, Any]]]:
        return list(
            await asyncio.gather(
                drive(mw, headers=[KEY]),
                drive(mw, headers=[KEY]),
                drive(mw, headers=[KEY]),
            )
        )

    results = asyncio.run(scenario())

    assert inner.calls == 1, "overlapping duplicates must be serialised, not run"
    replays = [
        r for r in results if b"idempotency-replayed" in headers_of(r)
    ]
    originals = [r for r in results if b"idempotency-replayed" not in headers_of(r)]
    assert len(originals) == 1
    assert len(replays) == 2
    assert {body_of(r) for r in results} == {b'{"ok":true}'}


def test_stored_body_is_redacted(tmp_path: Path) -> None:
    inner = CountingApp(body=f'{{"token":"{JWT_LIKE}"}}'.encode())
    mw = make_middleware(tmp_path, inner)

    asyncio.run(drive(mw, headers=[KEY]))
    second = asyncio.run(drive(mw, headers=[KEY]))

    replayed = body_of(second).decode()
    assert JWT_LIKE not in replayed
    assert "[REDACTED]" in replayed
    assert inner.calls == 1


# --- storage bounds -------------------------------------------------------


def test_old_records_are_pruned_on_write(tmp_path: Path) -> None:
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    database.idempotency_store("s", "old", "fp", 200, "application/json", "{}")
    with database.connect() as db:
        db.execute(
            "UPDATE idempotency SET created_at=? WHERE key='old'",
            ("2000-01-01T00:00:00+00:00",),
        )

    database.idempotency_store(
        "s",
        "new",
        "fp",
        200,
        "application/json",
        "{}",
        prune_before=(datetime.now(UTC) - RETENTION).isoformat(),
    )

    assert database.idempotency_lookup("s", "old") is None
    assert database.idempotency_lookup("s", "new") is not None


def test_row_count_is_capped(tmp_path: Path) -> None:
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    for index in range(10):
        database.idempotency_store(
            "s", f"key-{index}", "fp", 200, "application/json", "{}", max_rows=3
        )

    with database.connect() as db:
        remaining = [
            row[0]
            for row in db.execute("SELECT key FROM idempotency ORDER BY rowid")
        ]

    assert len(remaining) == 3
    assert remaining == ["key-7", "key-8", "key-9"]


def test_scope_digest_never_reveals_the_session_cookie() -> None:
    scope = session_scope(b"xgpt_session=super-secret-token")
    assert scope not in ("super-secret-token", "anon")
    assert len(scope) == 32
    assert session_scope(b"xgpt_session=super-secret-token") == scope
    assert session_scope(b"xgpt_session=other") != scope


def test_fingerprint_covers_method_path_and_body() -> None:
    base = request_fingerprint("POST", b"/a", b"", b"{}")
    assert base == request_fingerprint("POST", b"/a", b"", b"{}")
    assert base != request_fingerprint("PUT", b"/a", b"", b"{}")
    assert base != request_fingerprint("POST", b"/b", b"", b"{}")
    assert base != request_fingerprint("POST", b"/a", b"", b"[]")
    assert base != request_fingerprint("POST", b"/a", b"q=1", b"{}")


# --- integration through create_app --------------------------------------


def _headers(client: TestClient) -> dict[str, str]:
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    return _headers(client)


def test_create_conversation_is_idempotent(app: Any) -> None:
    with TestClient(app) as client:
        headers = _pair(client)
        key = {"Idempotency-Key": "conv-key-1"}

        first = client.post("/api/v1/conversations", headers={**headers, **key})
        second = client.post("/api/v1/conversations", headers={**headers, **key})

        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert second.json() == first.json()
        assert second.headers.get("Idempotency-Replayed") == "true"
        assert first.headers.get("Idempotency-Replayed") is None

        listed = client.get("/api/v1/conversations", headers=headers)
        assert len(listed.json()["conversations"]) == 1, "the action ran once"


def test_same_key_from_another_session_is_independent(app: Any) -> None:
    """A key is scoped to its session: another session runs its own action."""

    with TestClient(app) as client:
        headers = _pair(client)
        key = {"Idempotency-Key": "conv-key-2"}

        first = client.post("/api/v1/conversations", headers={**headers, **key})
        assert first.status_code == 201, first.text
        assert first.headers.get("Idempotency-Replayed") is None

        with TestClient(app) as second:
            token = issue_handoff_token(app.state.settings.data_dir)
            second.post(
                "/api/v1/auth/handoff",
                headers={"Origin": TEST_ORIGIN},
                json={"token": token},
            )
            other_headers = _headers(second)
            response = second.post(
                "/api/v1/conversations", headers={**other_headers, **key}
            )
            assert response.status_code == 201, response.text
            assert response.headers.get("Idempotency-Replayed") is None, (
                "another session must never receive this session's stored response"
            )

        # The original session still replays its own record.
        again = client.post("/api/v1/conversations", headers={**headers, **key})
        assert again.status_code == 201
        assert again.headers.get("Idempotency-Replayed") == "true"

        listed = client.get("/api/v1/conversations", headers=headers)
        assert len(listed.json()["conversations"]) == 1, "session one ran once"


def test_pairing_response_is_never_stored(app: Any) -> None:
    """``Set-Cookie`` responses are not persisted, so a retry can re-pair."""

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN, "Idempotency-Key": "pair-key-1"},
            json={"pairing_code": PAIRING_CODE},
        )

        assert response.status_code == 200, response.text
        assert response.headers.get("Idempotency-Replayed") is None
        assert client.cookies.get("xgpt_session")

        with app.state.database.connect() as db:
            stored = db.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0]
        assert stored == 0, "a credential-bearing response must never be persisted"


def test_requests_without_the_header_are_untouched(app: Any) -> None:
    with TestClient(app) as client:
        headers = _pair(client)

        first = client.post("/api/v1/conversations", headers=headers)
        second = client.post("/api/v1/conversations", headers=headers)

        assert first.status_code == 201
        assert second.status_code == 201
        assert second.json() != first.json()
        assert second.headers.get("Idempotency-Replayed") is None

        listed = client.get("/api/v1/conversations", headers=headers)
        assert len(listed.json()["conversations"]) == 2


def test_schema_version_is_10(tmp_path: Path) -> None:
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    with database.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 10
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "idempotency" in tables
