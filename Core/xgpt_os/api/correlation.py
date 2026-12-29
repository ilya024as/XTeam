"""HTTP face of correlation ids: resolve one per request, publish it back.

The domain half lives in ``xgpt_os.core.correlation`` (no Starlette imports
there); this module only adapts it to ASGI. It is registered **outermost** in
``create_app`` so even a request rejected by Host/Origin checks, or one that
never reaches a route, still carries a trace id.

Resolution rules:

* an inbound ``X-Correlation-ID`` is honoured when it is short and plain
  (``[A-Za-z0-9._:-]{1,64}``) — never a path, never control characters;
* anything else, or no header at all, gets a server-generated uuid hex;
* the resolved id is echoed on the response so a client can quote it when
  reporting a problem.
"""

from __future__ import annotations

import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from xgpt_os.core.correlation import correlation_scope, new_correlation_id

CORRELATION_HEADER = "X-Correlation-ID"

#: Deliberately narrow: the value is written to audit rows, so it must never
#: carry a newline, a path separator or anything that could confuse a log
#: reader or a downstream parser.
_INBOUND_PATTERN = re.compile(r"\A[A-Za-z0-9._:-]{1,64}\Z")


def resolve_correlation_id(raw: str | None) -> str:
    """Return a safe correlation id for an inbound header value."""

    if raw and _INBOUND_PATTERN.match(raw):
        return raw
    return new_correlation_id()


class CorrelationIdMiddleware:
    """Bind one correlation id to the request and echo it on the response."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inbound = None
        for name, value in scope.get("headers") or []:
            if name.lower() == b"x-correlation-id":
                inbound = value.decode("latin-1")
                break
        correlation_id = resolve_correlation_id(inbound)
        header = CORRELATION_HEADER.encode("ascii")

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                if not any(key.lower() == header for key, _ in headers):
                    headers.append((header, correlation_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        with correlation_scope(correlation_id):
            await self.app(scope, receive, send_with_id)
