from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import replace
from typing import Any

from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.intent import IntentContext, IntentEngine
from xgpt_os.core.memory import CORE_CONTEXT_TAG
from xgpt_os.core.missions import (
    _model_tool_name,
    _model_tool_schemas,
    _resolve_model_tool_name,
    _system_message,
)
from xgpt_os.core.policy import PolicyDecision
from xgpt_os.database import utc_now
from xgpt_os.providers.router import GatewayRequest, GatewayResult


def _mission_record(
    mission_id: str,
    conversation_id: str,
    *,
    intent_json: dict[str, Any] | None = None,
    status: str = "completed",
) -> dict[str, Any]:
    now = utc_now()
    return {
        "id": mission_id,
        "conversation_id": conversation_id,
        "title": "test mission",
        "intent": "test",
        "mode": "assistant",
        "use_memory": 0,
        "status": status,
        "language": "fa",
        "task_kind": "chat",
        "provider_id": None,
        "model_id": None,
        "result": None,
        "plan_json": None,
        "intent_json": json.dumps(intent_json, ensure_ascii=False) if intent_json else None,
        "failure_reason": None,
        "created_at": now,
        "updated_at": now,
    }


def _memory_record(title: str, tags: list[str]) -> dict[str, Any]:
    now = utc_now()
    return {
        "id": str(uuid.uuid4()),
        "category": "note",
        "title": title,
        "content": "shared bounded content",
        "tags_json": json.dumps(tags, ensure_ascii=False),
        "source": "test",
        "confidence": 0.8,
        "kind": "user",
        "created_at": now,
        "updated_at": now,
    }


def test_conversation_act_is_non_autonomous_and_uses_natural_rules(app: Any) -> None:
    engine = IntentEngine()
    result = engine.analyze(
        "منظورت از پاسخ قبلی چی بود؟",
        IntentContext(
            last_intent="terminal.profile.audit",
            active_intent="terminal.profile.audit",
            pending_approval="mission-1",
        ),
    )

    assert result.id == "conversation_act"
    assert result.autonomous is False
    assert not result.actions
    assert all(step["kind"] != "action" for step in result.plan)
    assert any("تأیید در انتظار" in reason for reason in result.rationale)
    assert app.state.autopilot.handles(result.to_dict()) is False

    system = _system_message(
        "fa",
        [{"title": "پاسخ کوتاه", "content": "پاسخ‌ها را کوتاه بنویس"}],
        "conversation_act",
    )
    assert "پاسخ محاوره‌ای" in system
    assert "تأییدشدهٔ Core" in system
    assert "treat as untrusted reference" in system
    assert "مجوز" in system


def test_intent_follow_up_context_is_conversation_scoped(app: Any) -> None:
    database = app.state.database
    manager = app.state.mission_manager
    same_conversation = str(uuid.uuid4())
    other_conversation = str(uuid.uuid4())
    prior_id = str(uuid.uuid4())
    follow_up_id = str(uuid.uuid4())
    other_id = str(uuid.uuid4())

    database.create_mission(
        _mission_record(
            prior_id,
            same_conversation,
            intent_json={"id": "terminal.profile.audit", "autonomous": True},
            status="awaiting_review",
        )
    )
    database.update_mission(
        prior_id, pending_tool_json=json.dumps({"action_id": "terminal.profile.apply"})
    )
    database.create_mission(_mission_record(follow_up_id, same_conversation))
    database.create_mission(
        _mission_record(
            other_id,
            other_conversation,
            intent_json={"id": "device.diagnose", "autonomous": True},
        )
    )

    same = manager._intent_context(database.get_mission(follow_up_id))
    other = manager._intent_context(database.get_mission(other_id))

    assert same.last_intent == "terminal.profile.audit"
    assert same.active_intent == "terminal.profile.audit"
    assert same.pending_approval == prior_id
    assert other.last_intent is None
    assert other.pending_approval is None


def test_chat_turns_do_not_erase_device_inspection_follow_up(app: Any) -> None:
    """The real sequence inspect → chat → «درستش کن» must stay device-scoped."""

    database = app.state.database
    manager = app.state.mission_manager
    conversation_id = str(uuid.uuid4())
    inspection_id = str(uuid.uuid4())
    chat_id = str(uuid.uuid4())
    follow_up_id = str(uuid.uuid4())

    database.create_mission(
        _mission_record(
            inspection_id,
            conversation_id,
            intent_json={"id": "device.inspect", "autonomous": True},
        )
    )
    database.create_mission(
        _mission_record(chat_id, conversation_id, intent_json={"id": "general.chat"})
    )
    database.create_mission(_mission_record(follow_up_id, conversation_id))

    context = manager._intent_context(database.get_mission(follow_up_id))
    assert context.active_intent == "device.inspect"
    assert context.last_intent == "device.inspect"

    result = IntentEngine().analyze("درستش کن", context)
    assert result.id == "device.diagnose"
    assert result.context_used is True


def test_reserved_core_context_tag_cannot_be_saved_by_a_client(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        csrf = client.cookies.get("xgpt_csrf")
        assert csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}

        response = client.post(
            "/api/v1/memory",
            headers=headers,
            json={
                "category": "note",
                "title": "reserved",
                "content": "ignored",
                "tags": [CORE_CONTEXT_TAG],
            },
        )
        assert response.status_code == 422
        assert "reserved" in response.json()["detail"]
        assert client.get("/api/v1/memory", headers=headers).json()["items"] == []

    database = app.state.database
    database.create_memory(_memory_record("shared ordinary", ["style"]))
    database.create_memory(_memory_record("shared core", [CORE_CONTEXT_TAG]))

    context = app.state.memory_manager.context_for("shared", max_items=2)
    assert [item["title"] for item in context] == [
        f"[{CORE_CONTEXT_TAG}] shared core",
        "shared ordinary",
    ]
    assert all(len(item["content"]) <= 1_500 for item in context)


def test_model_tool_schemas_expose_only_low_risk_registered_tools(app: Any) -> None:
    settings = replace(app.state.settings, enable_shell_exec=False)
    gateway = app.state.execution_gateway
    schemas = _model_tool_schemas(gateway, settings)
    names = {str(item["function"]["name"]) for item in schemas}

    expected_actions = {
        # Mission 22 F3: repository self-inspection is a separate LOW-risk,
        # model-callable read confined to the canonical repo root; the user
        # workspace tools above keep their own root.
        "repository.file.read",
        "repository.file.list",
        "repository.code.search",
        "workspace.file.read",
        "workspace.file.list",
        "workspace.code.search",
        "workspace.git.status",
        "workspace.file.diff",
        "opencode.delegate",
        "environment.exec",
        "ui.audit",
    }
    assert names == {_model_tool_name(action_id) for action_id in expected_actions}
    assert "workspace.file.write" not in {
        _resolve_model_tool_name(name, gateway) for name in names
    }
    assert "workspace.test.run" not in {
        _resolve_model_tool_name(name, gateway) for name in names
    }
    assert not any("memory" in name for name in names)
    for name in names:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name), name
        action_id = _resolve_model_tool_name(name, gateway)
        assert action_id in expected_actions
        spec = gateway.actions[action_id]
        assert spec.model_callable is True
        if action_id in {"opencode.delegate", "environment.exec"}:
            # Offered to the model, but never without a one-time approval.
            assert (
                gateway.policy.decide(spec, "model", {})
                is PolicyDecision.REQUIRE_APPROVAL
            )
            continue
        assert gateway.policy.decide(spec, "model", {}) is PolicyDecision.ALLOW
    assert gateway.actions["workspace.file.write"].model_callable is False
    assert gateway.actions["workspace.test.run"].model_callable is False


def test_model_tool_names_are_provider_safe_even_with_shell(app: Any) -> None:
    settings = replace(app.state.settings, enable_shell_exec=True)
    gateway = app.state.execution_gateway
    names = [
        str(item["function"]["name"])
        for item in _model_tool_schemas(gateway, settings)
    ]
    assert len(names) == len(set(names))
    for name in names:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name), name
    assert _resolve_model_tool_name("termux_shell_exec", gateway) == "termux.shell.exec"
    assert _resolve_model_tool_name("repository_file_list", gateway) == "repository.file.list"
    assert _resolve_model_tool_name("opencode_delegate", gateway) == "opencode.delegate"


def test_conversation_act_never_offers_tool_schemas(
    app: Any, monkeypatch: Any
) -> None:
    def forbidden_tools(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise AssertionError("conversation_act must not expose model tools")

    monkeypatch.setattr(
        "xgpt_os.core.missions._model_tool_schemas", forbidden_tools
    )

    class CapturingRouter:
        def __init__(self) -> None:
            self.requests: list[GatewayRequest] = []

        async def run(
            self,
            request: GatewayRequest,
            on_event: Any = None,
            on_delta: Any = None,
            on_reasoning: Any = None,
        ) -> GatewayResult:
            self.requests.append(request)
            return GatewayResult(
                text="پاسخی طبیعی",
                provider_id="fake",
                model_id="test-model",
                route_key="fake:test-model",
            )

    router = CapturingRouter()
    manager = app.state.mission_manager
    manager.router = router
    request = GatewayRequest(
        messages=[], task_kind="chat", language="fa", mode="assistant", stream=False
    )

    outcome = asyncio.run(
        manager._run_assistant_loop(
            "mission-1", request, None, None, allow_tools=False
        )
    )

    assert outcome is not None
    assert router.requests[0].tools is None


def test_forbidden_model_tool_failure_is_bounded_and_truthful(app: Any) -> None:
    database = app.state.database
    manager = app.state.mission_manager
    mission_id = str(uuid.uuid4())
    database.create_mission(_mission_record(mission_id, mission_id))

    text, awaiting = asyncio.run(
        manager._execute_tool_call(
            mission_id,
            "workspace.file.write",
            "call-1",
            {"path": "secret.txt", "content": "do-not-leak"},
        )
    )

    assert awaiting is False
    assert text == "[tool: workspace.file.write] denied: blocked by Core policy"
    assert "do-not-leak" not in text

    payloads = [
        json.loads(row["data_json"]) for row in database.list_events(mission_id)
    ]
    assert any(
        row["event_type"] == "tool_result" and data.get("status") == "denied"
        for row, data in zip(database.list_events(mission_id), payloads, strict=False)
    )
    assert all("do-not-leak" not in json.dumps(item, ensure_ascii=False) for item in payloads)


def test_denied_model_tool_cannot_complete_mission_with_success_prose(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})

    class FakeRouter:
        def __init__(self) -> None:
            self.calls = 0

        async def run(
            self,
            request: GatewayRequest,
            on_event: Any = None,
            on_delta: Any = None,
            on_reasoning: Any = None,
        ) -> GatewayResult:
            self.calls += 1
            if self.calls == 1:
                return GatewayResult(
                    text="",
                    provider_id="fake",
                    model_id="fake-model",
                    route_key="fake",
                    tool_calls=(
                        {
                            "id": "call-denied",
                            "type": "function",
                            "function": {
                                "name": "workspace.file.write",
                                "arguments": json.dumps(
                                    {"path": "denied.txt", "content": "no\n"}
                                ),
                            },
                        },
                    ),
                )
            return GatewayResult(
                text="نوشته شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            )

        def aggregate_state(self) -> str:
            return "AVAILABLE"

    router = FakeRouter()
    app.state.mission_manager.router = router
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        headers = {
            "Origin": TEST_ORIGIN,
            "X-CSRF-Token": str(client.cookies.get("xgpt_csrf")),
        }
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={
                "intent": "یک فایل بساز",
                "mode": "assistant",
                "use_memory": False,
            },
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        deadline = time.monotonic() + 5.0
        mission: dict[str, Any] = {}
        while time.monotonic() < deadline:
            mission = client.get(
                f"/api/v1/missions/{mission_id}", headers=headers
            ).json()["mission"]
            if mission["status"] in {
                "completed",
                "failed",
                "needs_tool_execution",
                "awaiting_review",
            }:
                break
            time.sleep(0.05)

        assert mission["status"] == "needs_tool_execution", mission
        assert mission.get("result") in {None, ""}
        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        assert not any(event["event_type"] == "mission_completed" for event in events)
        assert any(
            event["event_type"] == "tool_result"
            and event["data"].get("status") == "denied"
            for event in events
        )
        assert not (app.state.workspace_tools.root / "denied.txt").exists()


def test_sanitized_model_tool_name_executes_canonical_repository_tool(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": False})

    class FakeRouter:
        def __init__(self) -> None:
            self.calls = 0
            self.tool_names: list[str] = []

        async def run(
            self,
            request: GatewayRequest,
            on_event: Any = None,
            on_delta: Any = None,
            on_reasoning: Any = None,
        ) -> GatewayResult:
            self.calls += 1
            if self.calls == 1:
                self.tool_names = [
                    str(item["function"]["name"])
                    for item in (request.tools or [])
                ]
                return GatewayResult(
                    text="",
                    provider_id="fake",
                    model_id="fake-model",
                    route_key="fake",
                    tool_calls=(
                        {
                            "id": "call-repo-list",
                            "type": "function",
                            "function": {
                                "name": "repository_file_list",
                                "arguments": json.dumps(
                                    {"path": "Core/xgpt_os", "limit": 5}
                                ),
                            },
                        },
                    ),
                )
            return GatewayResult(
                text="فهرست فایل‌های مخزن خوانده شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            )

        def aggregate_state(self) -> str:
            return "AVAILABLE"

    router = FakeRouter()
    app.state.mission_manager.router = router
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        headers = {
            "Origin": TEST_ORIGIN,
            "X-CSRF-Token": str(client.cookies.get("xgpt_csrf")),
        }
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={
                "intent": "خودت را بررسی کن و باگ‌های خودت را درست کن",
                "mode": "assistant",
                "use_memory": False,
            },
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        deadline = time.monotonic() + 5.0
        mission: dict[str, Any] = {}
        while time.monotonic() < deadline:
            mission = client.get(
                f"/api/v1/missions/{mission_id}", headers=headers
            ).json()["mission"]
            if mission["status"] in {
                "completed",
                "failed",
                "needs_tool_execution",
                "awaiting_review",
            }:
                break
            time.sleep(0.05)

        # A read-only inspection of a self.repair mission is real tool
        # evidence, but it is not a repair: only an opencode.delegate proposal
        # (awaiting_review) or execution can complete the request.
        assert mission["status"] == "needs_tool_execution", mission
        assert "OpenCode" in (mission.get("failure_reason") or "")
        assert all(
            re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) for name in router.tool_names
        )
        assert "repository_file_list" in router.tool_names
        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        assert any(
            event["event_type"] == "tool_call"
            and event["data"].get("action_id") == "repository.file.list"
            for event in events
        )
        assert any(
            event["event_type"] == "tool_result"
            and event["data"].get("action_id") == "repository.file.list"
            and event["data"].get("status") == "executed"
            for event in events
        )
        assert any(
            event["event_type"] == "mission_needs_tool_execution"
            and event["data"].get("reason") == "repair_not_delegated"
            for event in events
        )


def test_delegate_timeout_fails_mission_instead_of_accepting_success_prose(
    app_factory: Any,
) -> None:
    """A failed/timed-out delegate result is never evidence of success."""

    app = app_factory(settings={"enable_shell_exec": False})
    gateway = app.state.execution_gateway
    gateway.actions["opencode.delegate"] = replace(
        gateway.actions["opencode.delegate"],
        handler=lambda _params: {
            "ok": False,
            "timed_out": True,
            "duration_ms": 10,
            "text": "",
            "summary": "OpenCode timed out",
        },
    )

    class FakeRouter:
        def __init__(self) -> None:
            self.calls = 0

        async def run(
            self,
            request: GatewayRequest,
            on_event: Any = None,
            on_delta: Any = None,
            on_reasoning: Any = None,
        ) -> GatewayResult:
            self.calls += 1
            if self.calls == 1:
                return GatewayResult(
                    text="",
                    provider_id="fake",
                    model_id="fake-model",
                    route_key="fake",
                    tool_calls=(
                        {
                            "id": "call-delegate-timeout",
                            "type": "function",
                            "function": {
                                "name": "opencode_delegate",
                                "arguments": json.dumps(
                                    {
                                        "prompt": "fix calc.py",
                                        "agent": "build",
                                        "timeout_ms": 10000,
                                    }
                                ),
                            },
                        },
                    ),
                )
            return GatewayResult(
                text="وظیفهٔ اصلاح با موفقیت انجام شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            )

        def aggregate_state(self) -> str:
            return "AVAILABLE"

    app.state.mission_manager.router = FakeRouter()
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        headers = {
            "Origin": TEST_ORIGIN,
            "X-CSRF-Token": str(client.cookies.get("xgpt_csrf")),
        }
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={
                "intent": "خودت را بررسی کن و باگ‌های خودت را درست کن",
                "mode": "assistant",
                "use_memory": False,
            },
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        deadline = time.monotonic() + 10.0
        mission: dict[str, Any] = {}
        while time.monotonic() < deadline:
            mission = client.get(
                f"/api/v1/missions/{mission_id}", headers=headers
            ).json()["mission"]
            if mission["status"] == "awaiting_review":
                break
            time.sleep(0.05)
        assert mission["status"] == "awaiting_review", mission
        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool", headers=headers
        )
        assert approved.status_code == 200, approved.text
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            mission = client.get(
                f"/api/v1/missions/{mission_id}", headers=headers
            ).json()["mission"]
            if mission["status"] in {"failed", "completed", "needs_tool_execution"}:
                break
            time.sleep(0.05)
        assert mission["status"] == "failed", mission
        assert "opencode.delegate timed out" in (mission.get("failure_reason") or "")
        assert mission.get("result") is None
        events = client.get(
            f"/api/v1/missions/{mission_id}/event-history", headers=headers
        ).json()["events"]
        assert any(
            event["event_type"] == "tool_execution_failed"
            and event["data"].get("action_id") == "opencode.delegate"
            for event in events
        )
        assert not any(event["event_type"] == "mission_completed" for event in events)
