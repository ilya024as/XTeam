"""Correlation ids: one opaque trace id per logical operation (spec C / D10).

A correlation id ties together every record a single request produces —
``audit_log`` rows written by the ``ExecutionGateway``, audit rows written
directly by a route, and ``mission_events`` — so an operator can trace one
operation end to end. It is opaque, non-secret and safe to store: no schema
migration is required.

The id of the request currently being served lives in a :class:`~contextvars.ContextVar`.
FastAPI runs sync routes in a threadpool and anyio copies the context into the
worker thread, so a value set by the HTTP middleware is visible to every
handler, gateway call and event write made while that request is in flight —
without threading it through 50+ call sites. A task created during the request
inherits it too; background work started outside a request simply sees ``None``
and falls back to a freshly generated id.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: The correlation id of the request being served, or ``None`` outside one.
_CURRENT: ContextVar[str | None] = ContextVar("xgpt_correlation_id", default=None)


def new_correlation_id() -> str:
    """Return a fresh correlation id for one logical operation.

    A correlation id ties together every audit row a single gateway execution
    produces (validation, approval, ALLOW/DENY) so an operator can trace one
    operation end-to-end. It is opaque, non-secret and safe to store in
    ``audit_log.details_json`` — no schema migration is required.
    """

    return uuid.uuid4().hex


def get_correlation_id() -> str | None:
    """The id of the in-flight request, or ``None`` when there is none."""

    return _CURRENT.get()


@contextmanager
def correlation_scope(correlation_id: str) -> Iterator[str]:
    """Bind ``correlation_id`` to the current context for the duration of a request.

    Always resets, including on the error path, so one request's id can never
    leak into the next.
    """

    token = _CURRENT.set(correlation_id)
    try:
        yield correlation_id
    finally:
        _CURRENT.reset(token)
