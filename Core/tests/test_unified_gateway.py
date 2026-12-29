"""The UnifiedGateway facade (D1 / spec C).

Three properties are proven to be the *same* objects the app already exposes
(no duplicated state), the operation methods are proven to delegate to the real
engines, and — most importantly — the facade is proven **not** to weaken the
approval or deny boundaries it fronts. A fourth test swaps a spy into
``app.state.unified_gateway`` and shows a real HTTP request going through it,
so a future route cannot silently keep reaching past the facade.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.policy import (
    ActionSpec,
    ApprovalRequired,
    PolicyDenied,
)
from xgpt_os.schemas import MissionCreate, RiskLevel


def _spec(action_id: str, *, risk: RiskLevel, model_callable: bool) -> ActionSpec:
    return ActionSpec(
        id=action_id,
        description=f"UnifiedGateway probe {action_id}",
        risk=risk,
        handler=lambda params: {"echo": params},
        validate=lambda params: params,
        model_callable=model_callable,
    )


def _audit(app: Any, action_id: str) -> list[tuple[str, str]]:
    with app.state.database.connect() as db:
        rows = db.execute(
            "SELECT actor, decision FROM audit_log WHERE action=? ORDER BY id",
            (action_id,),
        ).fetchall()
    return [(row["actor"], row["decision"]) for row in rows]


# --- structure --------------------------------------------------------------


def test_app_exposes_one_facade_over_the_same_three_services(app: Any) -> None:
    gateway = app.state.unified_gateway

    assert isinstance(gateway, UnifiedGateway)
    assert gateway.execution is app.state.execution_gateway
    assert gateway.models is app.state.model_router
    assert gateway.missions is app.state.mission_manager


def test_facade_holds_no_state_of_its_own(app: Any) -> None:
    """A delegation facade must not grow state of its own."""

    assert set(vars(app.state.unified_gateway)) == {
        "_execution",
        "_models",
        "_missions",
        "_events",
    }


def test_escape_hatch_reaches_the_real_registry_and_approvals(app: Any) -> None:
    gateway = app.state.unified_gateway

    assert gateway.execution.actions is app.state.execution_gateway.actions
    assert gateway.execution.approvals is app.state.execution_gateway.approvals
    assert gateway.execution.policy is app.state.execution_gateway.policy


def test_deferred_operations_are_not_declared(app: Any) -> None:
    """What does not exist yet must not look like it does.

    ``complete`` has no caller because no route drives ``ModelRouter.run``.
    ``subscribe`` used to be deferred too — D4 delivered the event bus, so it
    now exists and is exercised in ``test_event_bus.py``.
    """

    gateway = app.state.unified_gateway

    assert not hasattr(gateway, "complete")
    subscription = gateway.subscribe(kind="audit")
    try:
        assert subscription.drain() == []
    finally:
        subscription.close()
    assert gateway.events is app.state.events
    # …and the facade is not an ExecutionGateway: it has no action registry of
    # its own, which is exactly why callers that need one must say
    # ``gateway.execution``. (A silent ``.actions`` alias is how
    # ``tool_registry(facade)`` blew up with an AttributeError once already.)
    assert not hasattr(gateway, "actions")
    assert not hasattr(gateway, "approvals")


def test_tool_registry_takes_the_engine_not_the_facade(app: Any) -> None:
    """The documented escape hatch for callers that want the raw engine."""

    from xgpt_os.core.tools import tool_registry

    gateway = app.state.unified_gateway

    tools = tool_registry(gateway.execution)
    assert tools, "the app registers actions"
    assert any(item["id"] == "conversation.create" for item in tools)


def test_no_route_reaches_past_the_facade() -> None:
    """Static guard: no route may touch a raw authority on ``app.state``.

    The spy test above proves the happy path; this proves the source never
    regresses even for an endpoint no test happens to call.
    """

    from pathlib import Path

    routes_dir = Path(__file__).resolve().parents[1] / "xgpt_os" / "api" / "routes"
    banned = (
        "app.state.execution_gateway",
        "app.state.model_router",
        "app.state.mission_manager",
    )
    offenders = {
        path.name: [name for name in banned if name in path.read_text(encoding="utf-8")]
        for path in sorted(routes_dir.glob("*.py"))
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}

    assert offenders == {}, offenders


# --- delegation -------------------------------------------------------------


def test_execute_user_delegates_to_the_engine(app: Any) -> None:
    gateway = app.state.unified_gateway
    gateway.execution.register(
        _spec("facade.user", risk=RiskLevel.MEDIUM, model_callable=False)
    )

    result = gateway.execute_user("facade.user", {"n": 1})

    assert result == {"echo": {"n": 1}}
    assert _audit(app, "facade.user") == [("user", "ALLOW")]


async def test_execute_user_async_delegates_to_the_engine(app: Any) -> None:
    gateway = app.state.unified_gateway

    async def handler(params: dict[str, Any]) -> dict[str, Any]:
        return {"async": params}

    gateway.execution.register(
        ActionSpec(
            id="facade.async",
            description="Async handler probe",
            risk=RiskLevel.LOW,
            handler=handler,
            validate=lambda params: params,
            model_callable=False,
        )
    )

    assert await gateway.execute_user_async("facade.async", {"n": 2}) == {
        "async": {"n": 2}
    }
    assert _audit(app, "facade.async") == [("user", "ALLOW")]


async def test_chat_starts_a_mission_through_the_loop(app: Any) -> None:
    gateway = app.state.unified_gateway

    mission = await gateway.chat(MissionCreate(intent="report status"))

    try:
        assert mission["status"] == "queued"
        assert mission["intent"] == "report status"
        assert app.state.database.get_mission(mission["id"]) is not None
    finally:
        await gateway.missions.shutdown()


# --- the boundaries the facade must NOT weaken ------------------------------


def test_facade_does_not_bypass_the_approval_boundary(app: Any) -> None:
    """A model actor still needs a single-use approval through the facade."""

    gateway = app.state.unified_gateway
    gateway.execution.register(
        _spec("facade.gated", risk=RiskLevel.MEDIUM, model_callable=True)
    )

    with pytest.raises(ApprovalRequired) as pending:
        gateway.execute("facade.gated", {"n": 1}, actor="model")

    # The refusal is recorded as a pending approval, not as a silent pass.
    assert _audit(app, "facade.gated") == [("core", "REQUIRE_APPROVAL")]

    # The approval must be granted before the engine will consume it, and the
    # facade offers no shortcut around that.
    approval_id = pending.value.approval_id
    approvals = gateway.execution.approvals
    assert approvals.approve(approval_id, "facade.gated", {"n": 1}, actor="user")

    assert (
        gateway.execute(
            "facade.gated", {"n": 1}, actor="model", approval_id=approval_id
        )
        == {"echo": {"n": 1}}
    )
    rows = _audit(app, "facade.gated")
    assert rows[0] == ("core", "REQUIRE_APPROVAL")
    assert rows.count(("model", "ALLOW")) == 1
    assert rows[-1] == ("model", "ALLOW")


def test_facade_does_not_bypass_a_deny(app: Any) -> None:
    """A non-model-callable action stays denied for the model actor."""

    gateway = app.state.unified_gateway
    gateway.execution.register(
        _spec("facade.denied", risk=RiskLevel.LOW, model_callable=False)
    )

    with pytest.raises(PolicyDenied):
        gateway.execute("facade.denied", {}, actor="model")

    assert _audit(app, "facade.denied") == [("model", "DENY")]


def test_facade_does_not_bypass_the_permission_revocation_gate(app: Any) -> None:
    """A capability the owner revoked stays refused through the facade."""

    from xgpt_os.device.permissions import ACTION_TO_GRANT

    gateway = app.state.unified_gateway
    permissions = app.state.permission_center
    action_id = "workspace.file.read"
    grant_id = ACTION_TO_GRANT[action_id].id
    permissions.grant(grant_id, acknowledge=True)
    permissions.revoke(grant_id)

    try:
        with pytest.raises(PolicyDenied):
            gateway.execute_user(action_id, {"path": "README.md"})
    finally:
        permissions.grant(grant_id, acknowledge=True)

    with app.state.database.connect() as db:
        rows = db.execute(
            "SELECT decision, details_json FROM audit_log WHERE action=?",
            (action_id,),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["decision"] == "DENY"
    assert json.loads(rows[0]["details_json"])["reason"] == "permission_revoked"


# --- routes actually use it -------------------------------------------------


def test_routes_reach_the_facade_not_the_raw_services(app: Any) -> None:
    """Swap a spy in and watch a real HTTP request go through it.

    This is the test that stops the regression this change exists to prevent:
    if a route starts reading ``app.state.execution_gateway`` again, the spy
    sees nothing.
    """

    calls: list[str] = []
    original = app.state.unified_gateway

    class Spy(UnifiedGateway):
        def execute_user(
            self,
            action_id: str,
            raw_params: dict[str, Any],
            *,
            correlation_id: str | None = None,
        ) -> Any:
            calls.append(action_id)
            return super().execute_user(
                action_id, raw_params, correlation_id=correlation_id
            )

    app.state.unified_gateway = Spy(
        execution=original.execution,
        models=original.models,
        missions=original.missions,
    )
    try:
        with TestClient(app) as client:
            paired = client.post(
                "/api/v1/auth/pair",
                headers={"Origin": TEST_ORIGIN},
                json={"pairing_code": PAIRING_CODE},
            )
            assert paired.status_code == 200, paired.text
            csrf = client.cookies.get("xgpt_csrf")
            assert csrf

            created = client.post(
                "/api/v1/conversations",
                headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            )
            assert created.status_code == 201, created.text
    finally:
        app.state.unified_gateway = original

    assert "conversation.create" in calls, calls
