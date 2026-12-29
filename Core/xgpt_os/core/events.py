"""The canonical in-process event bus (D4).

One publish/subscribe channel for the records that used to be six unrelated
tables with no shared delivery path (``audit_log``, ``mission_events``,
``model_probes``, ``capability_checks``, ``shell_executions``,
``model_usage``).

**Two rules keep this safe:**

1. **The database stays the source of truth.** The bus never replaces a table
   and never carries data a reader could not re-read from SQLite. Readers
   replay from the table first and use the bus only as a *wake-up* signal, so
   an event published while a reader was between reads can never be lost —
   the worst case is the reader's own poll interval, exactly as before.
2. **It is in-process only.** Nothing here is exposed over HTTP. Audit events
   carry per-operation detail; serving them to a browser would need the same
   session/ownership authorisation the rest of the API has, and that has not
   been built. ``UnifiedGateway.subscribe`` exists for in-process readers;
   the mission SSE stream and the dashboard health guardian are the two
   current consumers.

Publishing happens at the two chokepoints that already exist:
``Database.add_audit`` (the single audit sink) and ``Database.add_event``
(the single ``mission_events`` writer), so no call site had to change.

Thread-safety: audit rows are written from FastAPI's sync-route threadpool,
so ``publish`` may be called from a thread other than the event loop's. It
takes a plain lock, appends to the bounded window, then hands each
subscription to its own loop with ``call_soon_threadsafe``. Subscriber
callbacks must be cheap — they run on the publishing thread and on the loop
thread — and must never block on I/O.
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Event:
    """One normalised record, whatever table it came from."""

    kind: str
    """``audit`` or ``mission`` today; new kinds are additive."""

    event_type: str
    """The action or event name (``conversation.create``, ``tool_call``…)."""

    message: str
    data: dict[str, Any]
    event_id: int | None = None
    """Row id in the owning table, when the record has one."""

    mission_id: str | None = None
    correlation_id: str | None = None
    created_at: str = ""

    def matches(
        self,
        *,
        kind: str | None = None,
        mission_id: str | None = None,
        correlation_id: str | None = None,
    ) -> bool:
        """Whether this event satisfies a subscription's filter."""

        if kind is not None and self.kind != kind:
            return False
        if mission_id is not None and self.mission_id != mission_id:
            return False
        if correlation_id is not None and self.correlation_id != correlation_id:
            return False
        return True


@dataclass(slots=True)
class _Subscription:
    """One registered reader; the bus owns its lifecycle."""

    kind: str | None = None
    mission_id: str | None = None
    correlation_id: str | None = None
    pending: deque[Event] = field(default_factory=deque)
    loop: asyncio.AbstractEventLoop | None = None
    wake: asyncio.Event | None = None
    closed: bool = False

    def matches(self, event: Event) -> bool:
        return event.matches(
            kind=self.kind,
            mission_id=self.mission_id,
            correlation_id=self.correlation_id,
        )


class Subscription:
    """Handle returned to a reader; ``close()`` is idempotent.

    Usable two ways: ``wait()``/``drain()`` for a poll-shaped loop that also
    reads a table (the mission SSE stream does this), or ``async for`` for a
    pure stream.

    **One rule prevents both a leak and a busy loop:** every arrival is
    *harvested* out of the shared queue into this reader's private buffer on
    the first ``wait()`` or ``drain()``. A reader that never drains would
    otherwise see ``wait()`` return immediately forever, and a reader that
    only awaited would accumulate events without bound. So:

    * ``async for`` — events are buffered for you, nothing is dropped;
    * table-backed readers — call ``drain()`` after ``wait()`` to discard what
      the table already holds (the table is the source of truth).
    """

    def __init__(self, bus: EventBus, sub: _Subscription) -> None:
        self._bus = bus
        self._sub = sub
        self._buffer: list[Event] = []

    # --- lifecycle ----------------------------------------------------------

    def close(self) -> None:
        """Stop receiving events and wake a parked reader. Idempotent."""

        if not self._sub.closed:
            self._sub.closed = True
            self._bus._detach(self._sub)
            self._buffer.clear()
            loop, wake = self._sub.loop, self._sub.wake
            if loop is not None and wake is not None:
                try:
                    loop.call_soon_threadsafe(wake.set)
                except RuntimeError:
                    # The reader's loop is gone; its task is gone with it.
                    pass

    def __enter__(self) -> Subscription:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    async def __aenter__(self) -> Subscription:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.close()

    # --- internals ----------------------------------------------------------

    def _harvest(self) -> None:
        """Move everything the publisher queued into this reader's buffer."""

        with self._bus._lock:
            if self._sub.pending:
                self._buffer.extend(self._sub.pending)
                self._sub.pending.clear()

    # --- poll-shaped consumption -------------------------------------------

    async def wait(self, timeout: float | None = None) -> bool:
        """Block until an event is pending, or ``timeout`` elapses.

        Returns ``True`` when the caller should drain. Pending events always
        win over the timeout, so a burst delivered between two awaits is never
        made to wait a second time.
        """

        sub = self._sub
        if sub.closed:
            return False
        loop = asyncio.get_running_loop()
        if sub.loop is None:
            sub.loop = loop
            sub.wake = asyncio.Event()
        self._harvest()
        if self._buffer:
            return True
        sub.wake.clear()
        # Re-check after clearing: a publisher may have harvested between the
        # first check and this clear, and its signal would be lost.
        self._harvest()
        if self._buffer:
            return True
        if timeout is None:
            await sub.wake.wait()
            self._harvest()
            return bool(self._buffer) and not sub.closed
        try:
            await asyncio.wait_for(sub.wake.wait(), timeout)
        except TimeoutError:
            return False
        self._harvest()
        return bool(self._buffer) and not sub.closed

    def drain(self) -> list[Event]:
        """Take everything buffered so far, discarding it."""

        self._harvest()
        events = self._buffer
        self._buffer = []
        return events

    # --- stream-shaped consumption -----------------------------------------

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> Event:
        while True:
            if self._buffer:
                return self._buffer.pop(0)
            if self._sub.closed:
                raise StopAsyncIteration
            # One wake per publish can leave a signal behind after a burst has
            # already been harvested (or after a close); an empty buffer is not
            # end-of-stream. Only close() ends the stream, and close() wakes us.
            await self.wait(timeout=None)


class EventBus:
    """Bounded, thread-safe, in-process publish/subscribe."""

    def __init__(self, *, window: int = 512) -> None:
        self._lock = threading.Lock()
        self._recent: deque[Event] = deque(maxlen=max(1, window))
        self._subs: list[_Subscription] = []

    # --- publishing ---------------------------------------------------------

    def publish(self, event: Event) -> Event:
        """Fan an event out to matching subscribers and remember it.

        Runs on the caller's thread — keep subscriber work trivial.
        """

        wakes: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        with self._lock:
            self._recent.append(event)
            for sub in self._subs:
                if sub.closed or not sub.matches(event):
                    continue
                # Append under the same lock _harvest() takes: extending and
                # clearing the queue from two threads without it can drop an
                # event, which used to end an async-for reader early.
                sub.pending.append(event)
                if sub.loop is not None and sub.wake is not None:
                    wakes.append((sub.loop, sub.wake))
        for loop, wake in wakes:
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                # The reader's loop is gone; it will never drain again.
                pass
        return event

    # --- subscribing --------------------------------------------------------

    def subscribe(
        self,
        *,
        kind: str | None = None,
        mission_id: str | None = None,
        correlation_id: str | None = None,
    ) -> Subscription:
        """Register a filtered reader. Always ``close()`` what you open."""

        sub = _Subscription(kind=kind, mission_id=mission_id, correlation_id=correlation_id)
        with self._lock:
            self._subs.append(sub)
        return Subscription(self, sub)

    def _detach(self, sub: _Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)
        sub.pending.clear()

    # --- inspection ---------------------------------------------------------

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return sum(1 for sub in self._subs if not sub.closed)

    def recent(
        self,
        *,
        limit: int = 100,
        kind: str | None = None,
        mission_id: str | None = None,
        correlation_id: str | None = None,
    ) -> list[Event]:
        """Newest-first slice of the bounded window (in-memory view only)."""

        with self._lock:
            snapshot = list(self._recent)
        wanted = [
            event
            for event in snapshot
            if event.matches(kind=kind, mission_id=mission_id, correlation_id=correlation_id)
        ]
        wanted.reverse()
        return wanted[: max(0, limit)]
