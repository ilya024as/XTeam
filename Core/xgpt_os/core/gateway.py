"""``UnifiedGateway`` — the single front door to XGPT's three authorities.

**Delegation only.** This class contains no policy, no state of its own and no
business logic; it holds references to the three existing services and routes
calls to them. ``ExecutionGateway`` remains the mutation engine, ``ModelRouter``
remains the provider authority and ``MissionManager`` remains the orchestration
loop — nothing here replaces or duplicates them.

Why it exists (D1): before this facade, 53 call sites across 8 route modules
reached into ``app.state`` for whichever service they happened to need, so
there was no single place to add cross-cutting behaviour (rate limiting per
action, audit enrichment, latency tracing) and no one boundary to audit. The
facade is that boundary.

Two shapes of access, both thin:

* the **operation methods** — :meth:`~UnifiedGateway.execute`,
  :meth:`~UnifiedGateway.execute_user`, :meth:`~UnifiedGateway.execute_user_async`
  and :meth:`~UnifiedGateway.chat` — cover the paths routes actually drive and
  are the natural home for future cross-cutting behaviour;
* the **authority properties** ``execution`` / ``models`` / ``missions`` are an
  explicit, documented escape hatch for the specialised surface (provider
  verification, mission introspection, the action registry, approvals) that
  would be pointless to mirror one-for-one here — mirroring it would just
  duplicate signatures and let them drift.

Naming note: the design sketch called the first constructor argument ``actions``.
It is named ``execution`` here because ``ExecutionGateway`` already exposes its
own ``.actions`` action registry, so ``gateway.actions`` would have meant two
different things depending on which object you held.

Deliberately **not** here, so nothing looks finished that is not:

* ``complete`` — no route drives ``ModelRouter.run``; the mission loop calls it
  internally. Adding a wrapper with no caller would be dead code.

``subscribe`` used to be in that list, waiting on the canonical event bus;
D4 delivered one (``core/events.py``), so it now exists and has a real
consumer — the mission SSE stream.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from xgpt_os.core.events import EventBus, Subscription

if TYPE_CHECKING:
    from xgpt_os.core.missions import MissionManager
    from xgpt_os.core.policy import ExecutionGateway
    from xgpt_os.providers.router import ModelRouter
    from xgpt_os.schemas import MissionCreate


class UnifiedGateway:
    """Thin, behaviour-preserving facade over the three authorities."""

    def __init__(
        self,
        *,
        execution: ExecutionGateway,
        models: ModelRouter,
        missions: MissionManager,
        events: EventBus | None = None,
    ) -> None:
        self._execution = execution
        self._models = models
        self._missions = missions
        self._events = events

    # --- authority properties (documented escape hatch) ---------------------

    @property
    def execution(self) -> ExecutionGateway:
        """The mutation engine: validation, approvals, audit, DENY/ALLOW."""

        return self._execution

    @property
    def events(self) -> EventBus | None:
        """The canonical event bus (D4), or ``None`` if none was wired."""

        return self._events

    @property
    def models(self) -> ModelRouter:
        """The provider authority: routes, probes, catalogs, cooldowns."""

        return self._models

    @property
    def missions(self) -> MissionManager:
        """The orchestration loop: plan, assistant loop, tool approvals."""

        return self._missions

    # --- operations (the paths routes actually drive) -----------------------

    def execute(
        self,
        action_id: str,
        raw_params: dict[str, Any],
        *,
        actor: str = "model",
        approval_id: str | None = None,
        correlation_id: str | None = None,
    ) -> Any:
        """Run one model-actor action; identical to ``ExecutionGateway.execute``."""

        return self._execution.execute(
            action_id,
            raw_params,
            actor=actor,
            approval_id=approval_id,
            correlation_id=correlation_id,
        )

    def execute_user(
        self,
        action_id: str,
        raw_params: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> Any:
        """Run one owner-initiated action on the documented I1 path."""

        return self._execution.execute_user(
            action_id, raw_params, correlation_id=correlation_id
        )

    async def execute_user_async(
        self,
        action_id: str,
        raw_params: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> Any:
        """Awaiting variant for coroutine handlers (mission cancel/delete)."""

        return await self._execution.execute_user_async(
            action_id, raw_params, correlation_id=correlation_id
        )

    async def chat(
        self, request: MissionCreate, conversation_id: str | None = None
    ) -> dict[str, Any]:
        """Start one orchestration run; identical to ``MissionManager.create``."""

        return await self._missions.create(request, conversation_id=conversation_id)

    # --- events (spec C's ``subscribe``, delivered by D4) --------------------

    def subscribe(
        self,
        *,
        kind: str | None = None,
        mission_id: str | None = None,
        correlation_id: str | None = None,
    ) -> Subscription:
        """Open a filtered, in-process view of the canonical event stream.

        Always ``close()`` it (or use it as an async context manager) — a
        leaked subscription keeps delivering events forever.

        **Not an HTTP API.** Audit events carry per-operation detail; serving
        them to a browser needs the same session and ownership checks the rest
        of the API has, and that has not been built. Callers inside a request
        must filter (``mission_id`` after an ownership check, or
        ``correlation_id``) rather than take the whole stream.
        """

        if self._events is None:
            raise RuntimeError(
                "No event bus is wired; create the app through create_app()."
            )
        return self._events.subscribe(
            kind=kind, mission_id=mission_id, correlation_id=correlation_id
        )
