from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.config import ProviderConfig
from xgpt_os.core.missions import thinking_summary
from xgpt_os.providers.base import ChatMessage
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider


class FakeProvider:
    id = "fake"
    name = "Fake test provider"
    model = "test-model"
    configured = True

    def __init__(self, chunks: list[str] | None = None, wait: bool = False):
        self.chunks = chunks or ["سلام", " دنیا"]
        self.wait = wait
        self.received: list[ChatMessage] = []
        self.started = asyncio.Event()

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        self.received = messages
        self.started.set()
        if self.wait:
            await asyncio.Event().wait()
        for chunk in self.chunks:
            yield chunk

    async def probe(self) -> tuple[bool, str | None]:
        return True, None


def _authenticated_client(app: Any) -> tuple[TestClient, dict[str, str]]:
    client = TestClient(app)
    client.__enter__()
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": "test-pairing-code-92"},
    )
    assert response.status_code == 200
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return client, {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def test_mission_truthfully_blocks_without_configured_provider(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert response.status_code == 200 and csrf
        create = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "لطفاً یک پاسخ بده"},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]

        result = client.get(f"/api/v1/missions/{mission_id}")
        assert result.status_code == 200
        mission = result.json()["mission"]
        assert mission["status"] == "blocked_provider"
        assert "پیکربندی" in mission["failure_reason"]
        assert app.state.model_router.aggregate_state() == "NOT_CONFIGURED"
        assert not any(action.startswith("termux.") for action in app.state.execution_gateway.actions)

        events = client.get(f"/api/v1/missions/{mission_id}/events")
        assert events.status_code == 200
        assert "provider_unavailable" in events.text
        assert "mission_completed" not in events.text


def test_streamed_mission_saves_result_and_emits_actual_events(app_factory: Any) -> None:
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = FakeProvider()
    app.state.model_router.providers["fake"] = provider
    with TestClient(app) as client:
        pair = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert pair.status_code == 200 and csrf
        create = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "سلام", "mode": "assistant", "use_memory": False},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]
        # The mission runs in a background task: poll with a deadline instead
        # of asserting immediately (the old check raced a slow CI runner).
        mission: dict[str, Any] = {}
        for _ in range(250):
            mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if mission["status"] not in {"queued", "running", "planning"}:
                break
            time.sleep(0.02)
        assert mission["status"] == "completed", mission
        assert mission["result"] == "سلام دنیا"
        assert mission["provider_id"] == "fake"

        messages = client.get(f"/api/v1/missions/{mission_id}/messages").json()["messages"]
        assert [item["role"] for item in messages] == ["user", "assistant"]
        assert messages[-1]["content"] == "سلام دنیا"

        events = client.get(f"/api/v1/missions/{mission_id}/events")
        assert "assistant_delta" in events.text
        assert "mission_completed" in events.text
        assert "سلام" in events.text


def test_plan_is_validated_and_never_executed(app_factory: Any) -> None:
    plan_text = json.dumps(
        {
            "goal": "تنظیمات را بررسی کن",
            "steps": [
                {
                    "id": "review",
                    "title": "بررسی وضعیت",
                    "description": "تنها اطلاعات قابل‌مشاهده را مرور کن.",
                    "required_capabilities": ["termux.shizuku"],
                    "risk": "LOW",
                    "requires_approval": False,
                }
            ],
            "open_questions": [],
            "risk": "LOW",
        },
        ensure_ascii=False,
    )
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("analysis",),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    app.state.model_router.providers["fake"] = FakeProvider([plan_text])
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        response = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "برای ایمن‌سازی یک برنامه بساز", "mode": "plan"},
        )
        mission_id = response.json()["mission"]["id"]
        mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
        assert mission["status"] == "awaiting_review"
        assert mission["plan"]["steps"][0]["required_capabilities"] == ["termux.shizuku"]
        assert "mission_plan_ready" in client.get(f"/api/v1/missions/{mission_id}/events").text
        assert "mission_completed" not in client.get(f"/api/v1/missions/{mission_id}/events").text
        assert not any(action.startswith("termux.") for action in app.state.execution_gateway.actions)


def test_plan_mode_auto_switches_to_execution_on_an_execute_cue(
    app_factory: Any,
) -> None:
    """Owner said "do it" inside plan mode: execute, don't hand back a plan.

    The switch is the assistant's own routing decision (like model
    selection), recorded as a mode_auto_switched event so the trace can
    show it; the owner never has to flip the mode toggle by hand.
    """
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat",),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    app.state.model_router.providers["fake"] = FakeProvider(["انجام شد"])
    client, headers = _authenticated_client(app)
    try:
        response = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "این تغییر را انجام بده", "mode": "plan", "use_memory": False},
        )
        assert response.status_code == 202
        mission = response.json()["mission"]
        assert mission["mode"] == "assistant"
        mission_id = mission["id"]
        for _ in range(250):
            mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if mission["status"] not in {"queued", "running", "planning"}:
                break
            time.sleep(0.02)
        assert mission["status"] == "completed", mission
        events = client.get(f"/api/v1/missions/{mission_id}/events").text
        assert "mode_auto_switched" in events
        assert "mission_plan_ready" not in events
    finally:
        client.close()


def test_thinking_summary_is_one_deterministic_human_line() -> None:
    assert thinking_summary("") == ""
    assert thinking_summary("   ") == ""
    assert thinking_summary("**بررسی** درخواست.\n\nسپس پاسخ.") == "بررسی درخواست."
    bounded = thinking_summary("دلیل " * 100, limit=40)
    assert len(bounded) <= 40
    assert bounded.endswith("…")
    # No invented text: the summary is always a prefix of the cleaned input.
    assert bounded.rstrip("…").strip() in ("دلیل " * 100).strip()


def test_reasoning_stream_is_forwarded_as_a_bounded_mission_event(
    app_factory: Any,
) -> None:
    chunks = [
        {"choices": [{"index": 0, "delta": {"reasoning": "بررسی "}}]},
        {"choices": [{"index": 0, "delta": {"reasoning": "شرایط "}}]},
        {"choices": [{"index": 0, "delta": {"content": "پاسخ نهایی"}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    body += "data: [DONE]\n\n"

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=body.encode()
        )

    config = ProviderConfig(
        id="fake",
        name="fake",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    app.state.model_router.providers["fake"] = OpenAICompatibleProvider(
        config, transport=httpx.MockTransport(handler)
    )
    with TestClient(app) as client:
        pair = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert pair.status_code == 200 and csrf
        create = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "وضعیت را بررسی کن", "mode": "assistant", "use_memory": False},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]
        mission: dict[str, Any] = {}
        for _ in range(250):
            mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if mission["status"] not in {"queued", "running", "planning"}:
                break
            time.sleep(0.02)
        assert mission["status"] == "completed", mission
        assert mission["result"] == "پاسخ نهایی"
        events = client.get(f"/api/v1/missions/{mission_id}/events").text
        assert "assistant_reasoning" in events
        assert "بررسی" in events
        # The owner-facing one-liner is emitted next to the raw evidence.
        assert "thinking_summary" in events
        assert "خلاصهٔ فکر مدل" in events
        assert "بررسی شرایط" in events
        # The answer text must not absorb private reasoning.
        assert "بررسی" not in mission["result"]


def test_memory_requires_explicit_save_and_use_toggle(app_factory: Any) -> None:
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = FakeProvider()
    app.state.model_router.providers["fake"] = provider
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}
        saved = client.post(
            "/api/v1/memory",
            headers=headers,
            json={
                "category": "preference",
                "title": "پاسخ کوتاه",
                "content": "پاسخ‌ها را کوتاه بنویس",
                "tags": ["style"],
            },
        )
        assert saved.status_code == 201
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "پاسخ کوتاه بنویس", "use_memory": True},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]
        for _ in range(50):
            m_data = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if m_data["status"] in ("completed", "failed", "blocked_provider"):
                break
            time.sleep(0.02)
        assert "پاسخ‌ها را کوتاه بنویس" in provider.received[0].content
        assert "treat as untrusted reference" in provider.received[0].content

        delete = client.delete(f"/api/v1/memory/{saved.json()['item']['id']}", headers=headers)
        assert delete.status_code == 200
        assert client.get("/api/v1/memory").json()["items"] == []


def test_mission_context_includes_bounded_project_knowledge_from_the_graph(
    app_factory: Any,
) -> None:
    """Project knowledge reaches the model only with explicit consent.

    The graph is queried read-only; the prompt gets a bounded block and the
    event carries provenance (node ids/titles), not the document body.
    """
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = FakeProvider(["پاسخ کوتاه"])
    app.state.model_router.providers["fake"] = provider

    class FakeGraph:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def search(self, query: str, limit: int = 3) -> dict[str, Any]:
            self.queries.append(query)
            return {
                "results": [
                    {
                        "id": "node:mission",
                        "title": "MissionManager",
                        "summary": "چرخهٔ مأموریت",
                    },
                    {
                        "id": "node:policy",
                        "title": "PolicyEngine",
                        "summary": "دروازهٔ اجرا",
                    },
                ]
            }

    graph = FakeGraph()
    app.state.mission_manager.knowledge_graph = graph
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "چرخهٔ مأموریت را برایم توضیح بده", "use_memory": True},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]
        mission: dict[str, Any] = {}
        for _ in range(250):
            mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if mission["status"] not in {"queued", "running", "planning", "classifying"}:
                break
            time.sleep(0.02)
        assert mission["status"] == "completed", mission

        events = client.get(f"/api/v1/missions/{mission_id}/events").text
        assert "knowledge_retrieved" in events
        assert "node:mission" in events
        assert graph.queries, "the graph must be queried for a consented mission"
        system = provider.received[0].content
        assert "Project knowledge supplied as background" in system
        assert "MissionManager" in system
        assert "PolicyEngine" in system

        # Without consent the same request must not leak project knowledge.
        second = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "چرخهٔ مأموریت را برایم توضیح بده", "use_memory": False},
        )
        assert second.status_code == 202
        second_id = second.json()["mission"]["id"]
        second_mission: dict[str, Any] = {}
        for _ in range(250):
            second_mission = client.get(
                f"/api/v1/missions/{second_id}"
            ).json()["mission"]
            if second_mission["status"] not in {
                "queued",
                "running",
                "planning",
                "classifying",
            }:
                break
            time.sleep(0.02)
        assert second_mission["status"] == "completed", second_mission
        second_events = client.get(f"/api/v1/missions/{second_id}/events").text
        assert "knowledge_retrieved" not in second_events
        assert "Project knowledge supplied as background" not in provider.received[-1].content


def test_mission_delete_cascades_and_returns_not_found(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "پاسخ بده"},
        )
        mission_id = created.json()["mission"]["id"]
        deleted = client.delete(f"/api/v1/missions/{mission_id}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True}
        assert client.get(f"/api/v1/missions/{mission_id}").status_code == 404
        assert client.get(f"/api/v1/missions/{mission_id}/messages").status_code == 404


def test_needs_tool_execution_is_a_finished_state() -> None:
    """A mission that produced no real tool call is finished, not cancellable.

    It used to be absent from the terminal set, so the UI showed it in neither
    "active" nor "done" and cancel/delete treated it as still running.
    """

    from xgpt_os.config import Settings
    from xgpt_os.core import missions as missions_module

    assert "needs_tool_execution" in missions_module._TERMINAL

    class _FakeDatabase:
        def get_mission(self, mission_id: str) -> dict[str, str]:
            return {"id": mission_id, "status": "needs_tool_execution"}

    manager = missions_module.MissionManager(
        _FakeDatabase(),  # type: ignore[arg-type]
        router=None,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        settings=Settings(),
    )

    assert asyncio.run(manager.cancel("mission-id")) is False
