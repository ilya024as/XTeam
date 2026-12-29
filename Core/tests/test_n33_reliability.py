"""N.33 reliability tests: router truthfulness, tool exclusion, context fit,
bounded retry, delegate permission/security helpers and shutdown helpers."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers.base import ChatMessage
from xgpt_os.providers.health import RetryPolicy
from xgpt_os.providers.router import GatewayError, GatewayRequest, ModelRouter


def _config(provider_id: str, *, priority: int = 100) -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        name=provider_id,
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis", "code"),
        priority=priority,
    )


def _settings(*configs: ProviderConfig, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "provider_configs": configs,
        "provider_retry_base_seconds": 0.05,
        "provider_retry_max_seconds": 0.06,
        **overrides,
    }
    return Settings(**values)


def _completion(text: str, model: str = "served-model") -> dict[str, Any]:
    return {
        "id": "chatcmpl-n33",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
    }


def _tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "ping",
                "description": "ping",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]


@pytest.mark.asyncio
async def test_tool_request_never_falls_back_to_text_only_model() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_completion("ok"))

    router = ModelRouter(_settings(_config("text-only")))
    router.providers["text-only"].transport = httpx.MockTransport(handler)
    assert router.routes["text-only::test-model"].descriptor.supports_tools is False

    with pytest.raises(GatewayError) as excinfo:
        await router.run(
            GatewayRequest(
                messages=[ChatMessage("user", "hello")],
                needs=frozenset({"tools"}),
                tools=_tools(),
                stream=False,
            )
        )
    assert excinfo.value.kind == "tools_unsupported"
    assert calls == 0


@pytest.mark.asyncio
async def test_tool_request_selects_only_tool_capable_route() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("tools-ok"))

    router = ModelRouter(
        _settings(_config("text", priority=1), _config("tool", priority=50))
    )
    router.routes["tool::test-model"].descriptor.supports_tools = True
    router.providers["tool"].transport = httpx.MockTransport(handler)

    result = await router.run(
        GatewayRequest(
            messages=[ChatMessage("user", "hello")],
            needs=frozenset({"tools"}),
            tools=_tools(),
            stream=False,
        )
    )
    assert result.provider_id == "tool"
    assert result.text == "tools-ok"


@pytest.mark.asyncio
async def test_prompt_too_large_for_context_is_skipped_with_evidence() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("large-ok"))

    router = ModelRouter(
        _settings(_config("small", priority=1), _config("large", priority=2))
    )
    router.routes["small::test-model"].descriptor.context_length = 1_000
    router.routes["large::test-model"].descriptor.context_length = 200_000
    router.providers["large"].transport = httpx.MockTransport(handler)
    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    # ~4 chars/token: this is ~2,000 tokens, larger than the 1,000 window.
    result = await router.run(
        GatewayRequest(
            messages=[ChatMessage("user", "x" * 8_000)],
            stream=False,
        ),
        on_event=on_event,
    )
    assert result.provider_id == "large"
    skipped = [data for kind, data in events if kind == "route_skipped"]
    assert any(
        item.get("route_key") == "small::test-model"
        and item.get("reason") == "context_limit"
        for item in skipped
    )


@pytest.mark.asyncio
async def test_no_route_fits_context_raises_honest_context_error() -> None:
    router = ModelRouter(_settings(_config("small")))
    router.routes["small::test-model"].descriptor.context_length = 500

    with pytest.raises(GatewayError) as excinfo:
        await router.run(
            GatewayRequest(
                messages=[ChatMessage("user", "x" * 8_000)],
                stream=False,
            )
        )
    assert excinfo.value.kind == "context_limit"


@pytest.mark.asyncio
async def test_fallback_records_selected_vs_actual_model_and_reason() -> None:
    async def limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429, headers={"Retry-After": "30"}, text="rate limited"
        )

    async def served(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("ok", model="provider-actual-v2"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(limited)
    router.providers["second"].transport = httpx.MockTransport(served)
    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    result = await router.run(
        GatewayRequest(
            messages=[ChatMessage("user", "hello")],
            stream=False,
        ),
        on_event=on_event,
    )
    assert result.provider_id == "second"
    assert result.selected_model_id == "test-model"
    assert result.actual_model_id == "provider-actual-v2"
    assert result.fallback_used is True
    assert result.fallback_reason
    assert "rate_limited" in result.fallback_reason
    fallback = [data for kind, data in events if kind == "fallback_selected"]
    assert fallback and fallback[0]["reason"].startswith("rate_limited")
    succeeded = [data for kind, data in events if kind == "provider_succeeded"]
    assert succeeded[0]["actual_model_id"] == "provider-actual-v2"
    assert succeeded[0]["selected_model_id"] == "test-model"
    assert succeeded[0]["usage"]["total_tokens"] == 15


@pytest.mark.asyncio
async def test_retry_attempts_are_bounded_even_if_caller_requests_more() -> None:
    calls = 0

    async def failure(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, text="boom")

    router = ModelRouter(_settings(_config("only")))
    router.providers["only"].transport = httpx.MockTransport(failure)

    with pytest.raises(GatewayError) as excinfo:
        await router.run(
            GatewayRequest(
                messages=[ChatMessage("user", "hello")],
                stream=False,
                max_attempts=50,
                allow_fallback=False,
            )
        )
    assert calls == 5
    assert excinfo.value.attempts == 5


def test_retry_policy_is_exponential_and_jittered_within_ceiling() -> None:
    policy = RetryPolicy(max_attempts=4, base_seconds=1.0, max_seconds=5.0)
    delays = [policy.delay(attempt) for attempt in range(1, 6)]
    assert all(0 < delay <= 5.0 for delay in delays)
    # attempt 4 raw is capped at 5, attempt 5 also capped at 5 (never infinite).
    assert delays[3] <= 5.0 and delays[4] <= 5.0
    # jitter varies across samples yet never exceeds the ceiling.
    samples = {round(policy.delay(1), 4) for _ in range(20)}
    assert len(samples) > 1
    assert max(samples) <= 1.15 * 1.0 + 1e-6


# ---------------------------------------------------------------------------
# Phase 4: per-mission baseline, real diff/test evidence and scoped rollback
# ---------------------------------------------------------------------------

def _make_project(tmp_path: Any) -> tuple[Any, Any]:
    from pathlib import Path

    base = Path(tmp_path)
    project = base / "repo"
    (project / "Core").mkdir(parents=True)
    (project / "Core" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (project / "README.md").write_text("clean\n", encoding="utf-8")
    (project / ".env").write_text("SECRET=keep\n", encoding="utf-8")
    workspace = base / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("notes\n", encoding="utf-8")
    return project, workspace


def test_baseline_detects_changes_and_rolls_back_only_mission_edits(tmp_path: Any) -> None:
    from xgpt_os.core.tools import WorkspaceTools

    project, workspace = _make_project(tmp_path)
    tools = WorkspaceTools(workspace, tmp_path / "state", project_root=project)
    # The project was already dirty before the mission started: rollback must
    # restore that pre-existing edit, not clean it to a committed state.
    (project / "README.md").write_text("dirty before mission\n", encoding="utf-8")
    captured = tools.begin_baseline("mission-1", scope="project")
    assert captured["ok"] is True and captured["status"] == "captured"
    assert captured["scope"] == "project"

    (project / "README.md").write_text("mission edit\n", encoding="utf-8")
    (project / "Core" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    (project / "Core" / "new_module.py").write_text("NEW = True\n", encoding="utf-8")
    (project / ".env").write_text("SECRET=changed\n", encoding="utf-8")

    summary = tools.change_summary("mission-1", scope="project")
    assert summary["available"] is True
    assert summary["status"] == "changed"
    changed = {item["path"]: item for item in summary["changed_files"]}
    assert changed["Core/app.py"]["status"] == "modified"
    assert changed["Core/new_module.py"]["status"] == "added"
    assert "Core/app.py" in summary["diff"]
    assert "+VALUE = 2" in summary["diff"]
    assert ".env" not in changed

    rollback = tools.rollback_baseline("mission-1", scope="project")
    assert rollback["ok"] is True
    assert rollback["status"] == "rolled_back"
    assert (project / "README.md").read_text(encoding="utf-8") == "dirty before mission\n"
    assert (project / "Core" / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert not (project / "Core" / "new_module.py").exists()
    # Secret files are outside the rollback scope and stay untouched.
    assert (project / ".env").read_text(encoding="utf-8") == "SECRET=changed\n"

    after = tools.change_summary("mission-1", scope="project")
    assert after["status"] == "unchanged"
    tools.clear_baseline("mission-1")


def test_baseline_separates_project_and_private_workspace_scopes(tmp_path: Any) -> None:
    from xgpt_os.core.tools import WorkspaceTools

    project, workspace = _make_project(tmp_path)
    tools = WorkspaceTools(workspace, tmp_path / "state", project_root=project)
    assert tools.begin_baseline("mission-2", scope="project")["status"] == "captured"
    assert tools.begin_baseline("mission-2", scope="workspace")["status"] == "captured"

    (project / "Core" / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
    (workspace / "notes.txt").write_text("mission notes\n", encoding="utf-8")

    project_summary = tools.change_summary("mission-2", scope="project")
    workspace_summary = tools.change_summary("mission-2", scope="workspace")
    assert [item["path"] for item in project_summary["changed_files"]] == ["Core/app.py"]
    assert [item["path"] for item in workspace_summary["changed_files"]] == ["notes.txt"]

    rolled = tools.rollback_baseline("mission-2", scope="project")
    assert rolled["status"] == "rolled_back"
    assert (project / "Core" / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    # Workspace change stays because only the project scope was rolled back.
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "mission notes\n"


# ---------------------------------------------------------------------------
# Phase 6: backend telemetry aggregates durable events without inventing state
# ---------------------------------------------------------------------------

class _TelemetryRouter:
    routes: dict[str, Any] = {}

    def aggregate_state(self) -> str:
        return "DEGRADED"

    def snapshot(self) -> dict[str, Any]:
        # Mirrors ModelRouter.snapshot(): provider rows come from list_models().
        return {
            "state": "DEGRADED",
            "providers": [
                {"id": "p1", "model": "fake/tool-model", "state": "OK"},
                {"id": "p2", "model": "fake/backup", "state": "DEGRADED"},
            ],
        }

    def free_tier_report(self) -> dict[str, Any]:
        return {"enabled": True}


def _telemetry_manager(tmp_path: Any) -> Any:
    from xgpt_os.config import Settings
    from xgpt_os.core.missions import MissionManager
    from xgpt_os.database import Database, utc_now

    database = Database(tmp_path / "telemetry.db")
    database.initialize()
    now = utc_now()
    database.create_mission(
        {
            "id": "m-telemetry",
            "conversation_id": "m-telemetry",
            "title": "تست",
            "intent": "تست تلمتری",
            "mode": "assistant",
            "use_memory": 0,
            "status": "completed",
            "language": "fa",
            "task_kind": "code",
            "provider_id": "p1",
            "model_id": "fake/tool-model",
            "result": "ok",
            "plan_json": None,
            "intent_json": None,
            "failure_reason": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    return MissionManager(
        database,
        router=_TelemetryRouter(),  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        settings=Settings(),
    )


def test_telemetry_aggregates_model_usage_changes_tests_and_verification(
    tmp_path: Any,
) -> None:
    manager = _telemetry_manager(tmp_path)
    db = manager.database
    db.add_event(
        "m-telemetry",
        "model_selected",
        "مدل انتخاب شد",
        {
            "provider_id": "p1",
            "model_id": "fake/tool-model",
            "selected_model_id": "fake/tool-model",
            "context_length": 10_000,
        },
    )
    db.add_event("m-telemetry", "provider_retry", "تلاش دوباره", {"attempt": 1})
    db.add_event(
        "m-telemetry",
        "fallback_selected",
        "جایگزین",
        {"reason": "rate_limited", "selected_model_id": "fake/tool-model"},
    )
    db.add_event(
        "m-telemetry",
        "provider_succeeded",
        "پاسخ",
        {
            "provider_id": "p1",
            "model_id": "fake/tool-model",
            "selected_model_id": "fake/tool-model",
            "actual_model_id": "served-v2",
            "fallback_reason": "rate_limited",
            "usage": {"prompt_tokens": 800, "completion_tokens": 200, "total_tokens": 1000},
        },
    )
    db.add_event(
        "m-telemetry",
        "lifecycle_stage",
        "مرحله",
        {"stage": "diff", "status": "completed"},
    )
    db.add_event(
        "m-telemetry",
        "changes_detected",
        "تغییرات",
        {
            "count": 1,
            "changed_files": [
                {"path": "Core/app.py", "status": "modified", "additions": 1, "deletions": 1, "scope": "project"}
            ],
            "diff": "-VALUE = 1\n+VALUE = 2",
            "scopes": ["project"],
        },
    )
    db.add_event(
        "m-telemetry",
        "verification_checked",
        "راستی‌آزمایی",
        {
            "status": "passed",
            "changed_files": [{"path": "Core/app.py", "status": "modified", "scope": "project"}],
            "tests": [{"target": "tests/test_app.py", "ok": True, "summary": "1 passed"}],
        },
    )

    data = manager.telemetry("m-telemetry")
    assert data is not None
    assert data["execution_status"] == "VERIFIED"
    assert data["stage"] == "diff"
    assert data["model"]["selected_model_id"] == "fake/tool-model"
    assert data["model"]["actual_model_id"] == "served-v2"
    assert data["model"]["retry_count"] == 1
    assert data["model"]["fallback_used"] is True
    assert data["model"]["fallback_reason"] == "rate_limited"
    assert data["usage"]["total_tokens"] == 1000
    assert data["usage"]["context_length"] == 10_000
    assert data["usage"]["context_utilization_pct"] == 8.0
    assert data["provider_health"]["state"] == "DEGRADED"
    assert data["provider_health"]["providers"][0]["provider_id"] == "p1"
    assert data["provider_health"]["providers"][0]["model_id"] == "fake/tool-model"
    assert data["provider_health"]["providers"][0]["state"] == "OK"
    assert data["provider_health"]["providers"][1]["state"] == "DEGRADED"
    assert data["changes"]["count"] == 1
    assert data["changes"]["diff"].startswith("-VALUE = 1")
    assert data["tests"]["status"] == "passed"
    assert data["tests"]["results"][0]["target"] == "tests/test_app.py"
    assert data["rollback"]["status"] == "kept_verified"
    assert data["failure_reason"] is None


def test_telemetry_marks_waiting_approval_and_failed_verification(tmp_path: Any) -> None:
    manager = _telemetry_manager(tmp_path)
    db = manager.database
    db.update_mission(
        "m-telemetry",
        status="awaiting_review",
        pending_tool_json=(
            '{"approval_id":"ap-9","action_id":"workspace.file.write","call_id":"c-1","params":{"path":"Core/app.py"}}'
        ),
    )
    waiting = manager.telemetry("m-telemetry")
    assert waiting is not None
    assert waiting["execution_status"] == "WAITING_APPROVAL"
    assert waiting["approval"]["waiting"] is True
    assert waiting["approval"]["pending"]["action_id"] == "workspace.file.write"

    db.update_mission("m-telemetry", status="failed", pending_tool_json=None)
    db.add_event(
        "m-telemetry",
        "changes_detected",
        "تغییرات",
        {"count": 1, "changed_files": [{"path": "Core/app.py", "status": "modified"}], "diff": ""},
    )
    db.add_event(
        "m-telemetry",
        "changes_rolled_back",
        "بازگردانی",
        {
            "status": "rolled_back",
            "reason": "verification_tests_failed",
            "restored": ["Core/app.py"],
            "removed": [],
            "failed": [],
        },
    )
    db.add_event(
        "m-telemetry",
        "verification_checked",
        "راستی‌آزمایی",
        {
            "status": "failed",
            "changed_files": [{"path": "Core/app.py", "status": "modified"}],
            "tests": [{"target": "tests/test_app.py", "ok": False, "summary": "failed"}],
        },
    )
    failed = manager.telemetry("m-telemetry")
    assert failed is not None
    assert failed["execution_status"] == "FAILED"
    assert failed["rollback"]["status"] == "rolled_back"
    assert failed["tests"]["status"] == "failed"
    assert failed["approval"]["waiting"] is False
