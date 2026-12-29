"""The canonical event bus (D4).

Two halves: the bus on its own (delivery, filtering, bounded window,
thread-safety, lifecycle) and the wiring (audit rows, mission rows, the shared
bus on app/database/gateway, and the mission SSE stream leaving no
subscription behind).

The safety property that matters most: **the table is still the source of
truth.** Nothing here lets a reader see an event the database does not have,
and no test may rely on the bus to carry data the reader could not re-read.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.dashboard_health import consume_events
from xgpt_os.core.events import Event, EventBus
from xgpt_os.database import Database, utc_now


def _event(kind: str = "audit", **overrides: Any) -> Event:
    payload: dict[str, Any] = {
        "kind": kind,
        "event_type": "demo.action",
        "message": "ALLOW",
        "data": {"k": 1},
    }
    payload.update(overrides)
    return Event(**payload)


def _mission(database: Database, mission_id: str) -> None:
    """``mission_events.mission_id`` is a foreign key: the row must exist."""

    now = utc_now()
    database.create_mission(
        {
            "id": mission_id,
            "conversation_id": mission_id,
            "title": "t",
            "intent": "demo",
            "mode": "assistant",
            "use_memory": 0,
            "status": "running",
            "language": "en",
            "task_kind": "chat",
            "provider_id": None,
            "model_id": None,
            "result": None,
            "plan_json": None,
            "intent_json": None,
            "failure_reason": None,
            "created_at": now,
            "updated_at": now,
        }
    )


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


# --- the bus on its own -----------------------------------------------------


def test_subscribers_receive_only_matching_events() -> None:
    bus = EventBus()
    missions = bus.subscribe(kind="mission", mission_id="m1")
    audits = bus.subscribe(kind="audit")
    try:
        bus.publish(_event("mission", mission_id="m1", event_type="tool_call"))
        bus.publish(_event("mission", mission_id="other", event_type="tool_call"))
        bus.publish(_event("audit", event_type="conversation.create"))

        assert [e.event_type for e in missions.drain()] == ["tool_call"]
        assert [e.event_type for e in audits.drain()] == ["conversation.create"]
        assert missions.drain() == []
    finally:
        missions.close()
        audits.close()


def test_filters_combine_and_correlation_id_is_a_first_class_filter() -> None:
    bus = EventBus()
    scoped = bus.subscribe(kind="audit", correlation_id="trace-1")
    try:
        bus.publish(_event("audit", correlation_id="trace-1"))
        bus.publish(_event("audit", correlation_id="trace-2"))
        bus.publish(_event("mission", correlation_id="trace-1"))

        assert len(scoped.drain()) == 1
    finally:
        scoped.close()


def test_close_stops_delivery_and_is_idempotent() -> None:
    bus = EventBus()
    subscription = bus.subscribe()
    subscription.close()
    subscription.close()

    bus.publish(_event())

    assert subscription.drain() == []
    assert bus.subscriber_count == 0
    assert bus.recent(limit=1), "closing a reader must not stop recording"


def test_window_is_bounded_and_returns_newest_first() -> None:
    bus = EventBus(window=3)
    for index in range(10):
        bus.publish(_event("audit", event_type=f"action-{index}"))

    assert [e.event_type for e in bus.recent(limit=10)] == [
        "action-9",
        "action-8",
        "action-7",
    ]
    assert bus.recent(limit=2)[0].event_type == "action-9"


async def test_wait_returns_immediately_when_events_are_already_pending() -> None:
    bus = EventBus()
    subscription = bus.subscribe(kind="audit")
    try:
        bus.publish(_event())

        assert await subscription.wait(timeout=0.0) is True
        assert [e.message for e in subscription.drain()] == ["ALLOW"]
        assert await subscription.wait(timeout=0.01) is False, "nothing left"
    finally:
        subscription.close()


async def test_async_for_yields_the_stream() -> None:
    bus = EventBus()
    subscription = bus.subscribe(kind="audit")
    bus.publish(_event("audit", event_type="first"))
    bus.publish(_event("audit", event_type="second"))

    received: list[str] = []
    async for event in subscription:
        received.append(event.event_type)
        if len(received) == 2:
            break
    subscription.close()

    assert received == ["first", "second"]


async def test_draining_lets_wait_block_again() -> None:
    """Regression: a reader that never drains spins at 100% CPU.

    ``wait()`` harvests arrivals into the reader's private buffer, so it
    reports "ready" until that buffer is taken. The mission SSE stream used to
    wait without draining and busy-looped forever — this pins the contract the
    route relies on: after a ``drain()``, waiting blocks again.
    """

    bus = EventBus()
    subscription = bus.subscribe(kind="mission")
    try:
        bus.publish(_event("mission"))

        assert await subscription.wait(timeout=0.0) is True
        subscription.drain()

        assert await subscription.wait(timeout=0.0) is False
    finally:
        subscription.close()


async def test_publish_from_a_worker_thread_wakes_a_waiting_reader() -> None:
    """Audit rows are written from FastAPI's sync-route threadpool."""

    bus = EventBus()
    subscription = bus.subscribe(kind="audit")
    try:
        # Bind the subscription to this loop while nothing is pending.
        assert await subscription.wait(timeout=0.01) is False

        loop = asyncio.get_running_loop()
        wait_task = asyncio.create_task(subscription.wait(timeout=3.0))
        await asyncio.sleep(0.05)  # make sure it is genuinely parked

        await loop.run_in_executor(
            None,
            lambda: bus.publish(
                _event("audit", event_type="from-thread", message="hi")
            ),
        )

        assert await wait_task is True
        assert [e.event_type for e in subscription.drain()] == ["from-thread"]
    finally:
        subscription.close()


async def test_a_stale_wake_without_an_event_does_not_end_the_stream() -> None:
    """Regression: a burst can leave one wake for an event already drained.

    The guardian reads the bus with ``async for``. Its first version exited
    after the first mission event because a leftover wake arrived with an
    empty buffer and ``__anext__`` treated it as end-of-stream.
    """

    bus = EventBus()
    subscription = bus.subscribe(kind="audit")
    try:
        reader = asyncio.create_task(subscription.__anext__())
        await asyncio.sleep(0.05)  # the reader is parked on its wake event
        # One signal whose event was already harvested is not end-of-stream.
        subscription._sub.wake.set()  # noqa: SLF001 - the regression is this race
        await asyncio.sleep(0.05)
        assert not reader.done(), "a wake without an event must not end the stream"

        bus.publish(_event("audit", event_type="kept"))
        event = await asyncio.wait_for(reader, timeout=1.0)
        assert event.event_type == "kept"
    finally:
        subscription.close()


async def test_close_wakes_a_parked_stream_reader() -> None:
    """An abandoned stream must stop, not hang, when another task closes it."""

    bus = EventBus()
    subscription = bus.subscribe(kind="audit")
    reader = asyncio.create_task(subscription.__anext__())
    await asyncio.sleep(0.05)
    subscription.close()
    try:
        await asyncio.wait_for(reader, timeout=1.0)
    except StopAsyncIteration:
        pass
    else:
        raise AssertionError("closing the subscription must end the stream")
    assert bus.subscriber_count == 0


async def test_async_for_keeps_every_event_published_from_a_thread() -> None:
    """The queue append must share the harvest lock or a burst drops events."""

    bus = EventBus()
    subscription = bus.subscribe(kind="audit")
    received: list[int] = []

    async def reader() -> None:
        async for event in subscription:
            received.append(int(event.data["index"]))

    task = asyncio.create_task(reader())
    try:
        await asyncio.sleep(0.05)  # ensure the reader is parked before the burst
        await asyncio.to_thread(
            lambda: [
                bus.publish(_event("audit", data={"index": index}))
                for index in range(100)
            ]
        )
        for _ in range(300):
            if len(received) == 100:
                break
            await asyncio.sleep(0.01)
        assert received == list(range(100))
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        subscription.close()


# --- wiring -----------------------------------------------------------------


def test_app_database_and_gateway_share_one_bus(app: Any) -> None:
    bus = app.state.events

    assert isinstance(bus, EventBus)
    assert app.state.database.events is bus
    assert app.state.unified_gateway.events is bus


def test_a_database_without_a_bus_still_writes(tmp_path: Path) -> None:
    """Wiring is optional: a bare store must never need a subscriber."""

    database = Database(tmp_path / "state" / "xgpt.sqlite3")

    assert database.events is None
    database.add_audit("user", "demo.action", "ALLOW", {"k": 1})
    _mission(database, "m1")
    event_id = database.add_event("m1", "note", "hello", {"a": 1})

    assert event_id > 0
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) n FROM audit_log").fetchone()["n"] == 1


def test_audit_rows_reach_the_bus_with_the_request_correlation_id(
    app: Any, client: TestClient
) -> None:
    headers = _pair(client)

    created = client.post("/api/v1/conversations", headers=headers)
    assert created.status_code == 201, created.text

    correlation_id = created.headers.get("X-Correlation-ID")
    assert correlation_id

    audits = app.state.events.recent(kind="audit", limit=10)
    assert audits, "the conversation.create audit row must be published"
    assert audits[0].event_type == "conversation.create"
    assert audits[0].correlation_id == correlation_id

    # The published event agrees with the row that is actually stored.
    with app.state.database.connect() as connection:
        row = connection.execute(
            "SELECT details_json FROM audit_log WHERE action='conversation.create'"
        ).fetchone()
    assert audits[0].data == json.loads(row["details_json"])


def test_mission_events_reach_the_bus_with_their_row_id(app: Any) -> None:
    database = app.state.database
    _mission(database, "mission-x")

    event_id = database.add_event("mission-x", "tool_call", "ran", {"n": 1})

    published = app.state.events.recent(kind="mission", limit=5)
    assert published, "add_event is the single mission_events writer"
    assert published[0].event_id == event_id
    assert published[0].mission_id == "mission-x"
    assert published[0].event_type == "tool_call"


def test_mission_stream_leaves_no_subscription_behind(app_factory: Any) -> None:
    """An abandoned or finished stream must not keep delivering forever."""

    app = app_factory()
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "یک پاسخ کوتاه بده"},
        )
        assert created.status_code == 202, created.text
        mission_id = created.json()["mission"]["id"]

        # No provider is configured, so the mission reaches a terminal state;
        # wait for it here, otherwise the stream would loop forever.
        status = client.get(f"/api/v1/missions/{mission_id}", headers=headers)
        assert status.json()["mission"]["status"] in {
            "blocked_provider",
            "failed",
            "completed",
        }
        # The guardian holds one long-lived subscription for the app's whole
        # lifetime; the stream must never add another one on top of it.
        baseline = app.state.events.subscriber_count
        assert baseline == 1, "the guardian consumer must be running"
        stream = client.get(f"/api/v1/missions/{mission_id}/events", headers=headers)
        assert stream.status_code == 200
        assert app.state.events.subscriber_count == baseline, "subscription leaked"


def test_guardian_consumer_invalidates_its_cache_on_a_bus_event() -> None:
    """A section that just changed must not be served from the 15-second cache."""

    bus = EventBus()

    class _Agent:
        def __init__(self) -> None:
            self.invalidated = 0

        def invalidate(self) -> None:
            self.invalidated += 1

    agent = _Agent()

    async def scenario() -> None:
        task = asyncio.create_task(consume_events(bus, agent))
        for _ in range(200):
            if bus.subscriber_count == 1:
                break
            await asyncio.sleep(0.005)
        assert bus.subscriber_count == 1
        bus.publish(_event())
        for _ in range(200):
            if agent.invalidated:
                break
            await asyncio.sleep(0.005)
        assert agent.invalidated == 1
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert bus.subscriber_count == 0, "the consumer must close its subscription"

    asyncio.run(scenario())
