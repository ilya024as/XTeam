"""``Idempotency-Key`` support for mutating API requests (spec C contract).

A mobile client on a flaky link can send the same ``POST`` twice: the first
response is lost, the action ran, and the retry duplicates it. When a request
carries an ``Idempotency-Key`` header the first **successful** response is
remembered and any later replay of the same key returns that stored response
instead of re-running the handler.

Safety properties (these are the point of the module, not implementation
detail):

* **Opt-in.** A request without the header is passed through untouched.
* **Scoped.** Records are keyed by ``(session-cookie digest, key)``, so one
  session can never replay another session's stored response.
* **Payload-checked.** The same key with a different method/path/body is a
  ``409``, never a silently wrong answer.
* **Nothing sensitive is stored.** Only ``2xx`` responses are remembered,
  responses carrying ``Set-Cookie`` are skipped (a replay must be able to
  re-issue its own session), the body is passed through
  ``security.redact_secrets``, and oversized or streaming responses are never
  buffered.
* **Errors are not sticky.** A ``4xx``/``5xx`` is never stored, so a client
  that fixes its request can retry the same key.

The store lives in the single canonical SQLite database (``idempotency``
table, schema v10). This module contains no business logic: it delegates all
storage to ``Database``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from xgpt_os.database import Database
from xgpt_os.security import SESSION_COOKIE, redact_secrets

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotency-Replayed"

#: Only these methods mutate; ``GET``/``HEAD``/``DELETE`` are never buffered.
IDEMPOTENT_METHODS = frozenset({"POST", "PUT", "PATCH"})

#: Printable ASCII, 1..200 chars — the same envelope OpenAI/Stripe style keys
#: use. Anything else is a client bug, answered with ``400`` before the body
#: is read.
_KEY_PATTERN = re.compile(r"\A[\x21-\x7e]{1,200}\Z")

#: A response larger than this is forwarded without being considered for
#: replay, so a big payload can never be held in memory or written to disk.
MAX_BUFFERED_BODY = 256 * 1024

#: Stored records older than this are dropped on the next write.
RETENTION = timedelta(days=7)

#: Concurrent duplicates with the same key are serialised per key; the table
#: is bounded so this map cannot grow without limit.
_MAX_LOCKS = 1024


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def session_scope(raw_cookies: bytes) -> str:
    """Stable, non-reversible identity for the record scope.

    Only a digest of the session cookie is ever persisted, so the idempotency
    table can never be used to recover a session token.
    """

    for part in raw_cookies.split(b";"):
        name, _, value = part.strip().partition(b"=")
        if name == SESSION_COOKIE.encode("ascii") and value:
            return _digest(value)[:32]
    return "anon"


def request_fingerprint(method: str, path: bytes, query: bytes, body: bytes) -> str:
    """Digest of everything that must match for a replay to be legitimate."""

    hasher = hashlib.sha256()
    for piece in (method.encode("ascii"), b"\n", path, b"\n", query, b"\n", body):
        hasher.update(piece)
    return hasher.hexdigest()


def _header_value(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1")
    return None


def _has_header(headers: list[tuple[bytes, bytes]], name: bytes) -> bool:
    return any(key.lower() == name for key, _ in headers)


def _is_streaming(headers: list[tuple[bytes, bytes]]) -> bool:
    content_type = _header_value(headers, b"content-type") or ""
    return "text/event-stream" in content_type


async def _send_json(send: Send, status: int, detail: str) -> None:
    payload = json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class IdempotencyMiddleware:
    """ASGI middleware implementing the ``Idempotency-Key`` contract.

    Registered innermost in ``create_app`` so that security headers, CSRF,
    rate limiting and the request-size cap still apply to both the original
    request and every replayed response.
    """

    def __init__(self, app: ASGIApp, *, database: Database):
        self.app = app
        self.database = database
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    # -- locking ---------------------------------------------------------

    def _lock_for(self, record_key: tuple[str, str]) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock_loop is not loop:
            # Locks are bound to the loop that first awaited them; a fresh
            # loop (test client, reload) must not inherit stale ones.
            self._locks.clear()
            self._lock_loop = loop
        lock = self._locks.get(record_key)
        if lock is None:
            if len(self._locks) >= _MAX_LOCKS:
                for stale in [
                    key for key, held in self._locks.items() if not held.locked()
                ]:
                    del self._locks[stale]
            lock = asyncio.Lock()
            self._locks[record_key] = lock
        return lock

    # -- storage ---------------------------------------------------------

    def _store_if_eligible(
        self,
        *,
        status: int | None,
        headers: list[tuple[bytes, bytes]],
        body: bytes,
        scope: str,
        key: str,
        fingerprint: str,
    ) -> None:
        """Persist a response only when a replay of it would be safe."""

        if status is None or not 200 <= status < 300:
            return  # errors must stay retryable
        if _has_header(headers, b"set-cookie"):
            return  # never persist a credential-bearing response
        content_type = _header_value(headers, b"content-type") or "application/json"
        if _is_streaming(headers):
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return  # binary payloads are not replayable
        self.database.idempotency_store(
            scope,
            key,
            fingerprint,
            status,
            content_type,
            redact_secrets(text),
            prune_before=(
                datetime.now(UTC) - RETENTION
            ).isoformat(),
        )

    async def _replay(self, send: Send, row: Any) -> None:
        body = str(row["body"]).encode("utf-8")
        content_type = str(row["content_type"]).encode("latin-1")
        await send(
            {
                "type": "http.response.start",
                "status": int(row["status"]),
                "headers": [
                    (b"content-type", content_type),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (REPLAYED_HEADER.encode("ascii"), b"true"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    # -- request handling ------------------------------------------------

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "")).upper()
        if method not in IDEMPOTENT_METHODS:
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path", ""))
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = list(scope.get("headers") or [])
        raw_key = _header_value(headers, b"idempotency-key")
        if raw_key is None:
            await self.app(scope, receive, send)
            return

        key = raw_key.strip()
        if not _KEY_PATTERN.match(key):
            await _send_json(send, 400, "Invalid Idempotency-Key")
            return

        body = await self._buffer(receive)
        if body is None:  # client disconnected while sending
            return

        scope_id = session_scope(_cookie_header(headers))
        fingerprint = request_fingerprint(
            method,
            path.encode("utf-8"),
            bytes(scope.get("query_string", b"")),
            body,
        )
        record_key = (scope_id, key)

        async with self._lock_for(record_key):
            row = self.database.idempotency_lookup(scope_id, key)
            if row is not None:
                if str(row["fingerprint"]) != fingerprint:
                    await _send_json(
                        send,
                        409,
                        "Idempotency-Key was already used with a different "
                        "request payload",
                    )
                    return
                await self._replay(send, row)
                return
            await self._forward(scope, receive, send, body, scope_id, key, fingerprint)

    async def _buffer(self, receive: Receive) -> bytes | None:
        """Read the whole request body once so it can be replayed downstream."""

        chunks: list[bytes] = []
        while True:
            message = await receive()
            kind = message["type"]
            if kind == "http.disconnect":
                return None
            if kind == "http.request":
                chunks.append(message.get("body", b""))
                if not message.get("more_body"):
                    return b"".join(chunks)

    async def _forward(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        body: bytes,
        scope_id: str,
        key: str,
        fingerprint: str,
    ) -> None:
        buffered: list[Message] = []
        chunks: list[bytes] = []
        status: int | None = None
        response_headers: list[tuple[bytes, bytes]] = []
        passthrough = False
        total = 0

        async def replayed_receive() -> Message:
            return {"type": "http.request", "body": body, "more_body": False}

        async def capture(message: Message) -> None:
            nonlocal status, passthrough, total
            if message["type"] == "http.response.start":
                status = int(message["status"])
                response_headers[:] = list(message.get("headers") or [])
                if _is_streaming(response_headers):
                    passthrough = True
            if passthrough:
                await send(message)
                return
            buffered.append(message)
            if message["type"] != "http.response.body":
                return
            chunk = message.get("body", b"")
            total += len(chunk)
            chunks.append(chunk)
            if total > MAX_BUFFERED_BODY:
                # Too big to replay: flush what is held and stop watching.
                for held in buffered:
                    await send(held)
                buffered.clear()
                chunks.clear()
                passthrough = True
                return
            if message.get("more_body"):
                return
            self._store_if_eligible(
                status=status,
                headers=response_headers,
                body=b"".join(chunks),
                scope=scope_id,
                key=key,
                fingerprint=fingerprint,
            )
            for held in buffered:
                await send(held)
            buffered.clear()

        try:
            await self.app(scope, replayed_receive, capture)
        except BaseException:
            # Never leave a half-sent response behind if the inner app blew up;
            # nothing was stored, so the client may safely retry this key.
            for held in buffered:
                await send(held)
            buffered.clear()
            raise


def _cookie_header(headers: list[tuple[bytes, bytes]]) -> bytes:
    for name, value in headers:
        if name.lower() == b"cookie":
            return value
    return b""
