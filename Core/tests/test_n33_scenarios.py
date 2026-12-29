"""N.33 Phase 5 clone-level scenarios: verification rollback, provider
disconnect/TPM fallback, mission cancellation and restart/workspace recovery."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.core.missions import MissionManager
from xgpt_os.core.tools import WorkspaceTools
from xgpt_os.database import Database, utc_now
from xgpt_os.providers.base import ChatMessage
from xgpt_os.providers.router import GatewayRequest, GatewayResult, ModelRouter


def _mission_record(mission_id: str, *, status: str = "queued") -> dict[str, Any]:
    now = utc_now()
    return {
        "id": mission_id,
        "conversation_id": mission_id,
        "title": "scenario",
        "intent": "scenario",
        "mode": "assistant",
        "use_memory": 0,
        "status": status,
        "language": "fa",
        "task_kind": "code",
        "provider_id": None,
        "model_id": None,
        "result": None,
        "plan_json": None,
        "intent_json": None,
        "failure_reason": None,
        "created_at": now,
        "updated_at": now,
    }


def _make_repo_clone(tmp_path: Path) -> Path:
    """A temp clone-like project with a real pytest suite and no live repo access."""

    root = tmp_path / "repo"
    package = root / "Core" / "xgpt_os"
    tests = root / "Core" / "tests"
    package.mkdir(parents=True)
    tests.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "module.py").write_text(
        "def add(a, b):\n    return a + b\n", encoding="utf-8"
    )
    (tests / "test_module.py").write_text(
        "from xgpt_os.module import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    venv_bin = root / "Core" / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    venv_python = venv_bin / "python"
    venv_python.write_text(
        "#!/bin/sh\n"
        f"exec '{Path(os.sys.executable)}' \"$@\"\n",
        encoding="utf-8",
    )
    venv_python.chmod(0o755)
    return root


def _scenario_manager(tmp_path: Path, project: Path) -> MissionManager:
    state = tmp_path / "state"
    database = Database(state / "xgpt.db")
    database.initialize()
    database.create_mission(_mission_record("m-scenario"))
    settings = Settings(environment="test", data_dir=state)
    tools = WorkspaceTools(tmp_path / "workspace", state, project_root=project)
    return MissionManager(
        database,
        router=None,  # type: ignore[arg-type]
        memory=None,  # type: ignore[arg-type]
        settings=settings,
        workspace_tools=tools,
    )


def test_intentional_failing_test_is_detected_rolled_back_and_reported(
    tmp_path: Path,
) -> None:
    project = _make_repo_clone(tmp_path)
    manager = _scenario_manager(tmp_path, project)
    tools = manager.workspace_tools
    assert tools is not None
    assert tools.begin_baseline("m-scenario", scope="project")["status"] == "captured"

    # The clone receives an intentional regression: a source change plus a
    # test that fails because the regression breaks the real assertion.
    (project / "Core" / "xgpt_os" / "module.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8"
    )
    changes = tools.change_summary("m-scenario", scope="project")
    assert changes["status"] == "changed"
    assert any(
        item["path"] == "Core/xgpt_os/module.py" for item in changes["changed_files"]
    )

    verification = manager._verify_changes("m-scenario")
    assert verification is not None
    assert verification["status"] == "failed"
    assert verification["tests"], verification
    assert verification["tests"][0]["target"] == "tests/test_module.py"
    assert verification["tests"][0]["ok"] is False

    result = GatewayResult(
        text="انجام شد",
        provider_id="fake",
        model_id="fake/model",
        route_key="fake::fake/model",
    )
    manager._finish_mission("m-scenario", result, "انجام شد")

    mission = manager.database.get_mission("m-scenario")
    assert mission is not None
    assert mission["status"] == "failed"
    assert "راستی‌آزمایی" in (mission["failure_reason"] or "")
    # The unsuccessful change was rolled back to the pre-mission baseline.
    assert (project / "Core" / "xgpt_os" / "module.py").read_text(encoding="utf-8") == (
        "def add(a, b):\n    return a + b\n"
    )
    events = [row["event_type"] for row in manager.database.list_events("m-scenario")]
    assert "test_result" in events
    assert "verification_checked" in events
    assert "changes_rolled_back" in events
    assert "verification_failed" in events


class _BrokenStream(httpx.AsyncByteStream):
    async def __aiter__(self) -> Any:
        yield b'data: {"choices":[{"index":0,"delta":{"content":"partial"}}]}\n\n'
        raise httpx.ReadError("connection dropped mid-stream")

    async def aclose(self) -> None:
        return None


def _router_config(provider_id: str, *, priority: int = 100) -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        name=provider_id,
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis", "code"),
        priority=priority,
    )


def _settings(*configs: ProviderConfig) -> Settings:
    return Settings(
        provider_configs=configs,
        provider_retry_base_seconds=0.05,
        provider_retry_max_seconds=0.06,
    )


def _ok_completion(text: str = "recovered", model: str = "actual-model") -> dict[str, Any]:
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
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


@pytest.mark.asyncio
async def test_provider_disconnect_mid_stream_falls_back_with_evidence() -> None:
    calls = {"primary": 0, "backup": 0}

    async def primary(request: httpx.Request) -> httpx.Response:
        calls["primary"] += 1
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_BrokenStream(),
            request=request,
        )

    async def backup(request: httpx.Request) -> httpx.Response:
        calls["backup"] += 1
        return httpx.Response(200, json=_ok_completion("backup-ok", "backup-actual"))

    router = ModelRouter(
        _settings(
            _router_config("primary", priority=1),
            _router_config("backup", priority=50),
        )
    )
    router.providers["primary"].transport = httpx.MockTransport(primary)
    router.providers["backup"].transport = httpx.MockTransport(backup)
    events: list[tuple[str, dict[str, Any]]] = []
    deltas: list[str] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    async def on_delta(text: str) -> None:
        deltas.append(text)

    request = GatewayRequest(
        messages=[ChatMessage("user", "hello")],
        stream=True,
        max_attempts=2,
    )
    result = await router.run(request, on_event=on_event, on_delta=on_delta)

    assert result.provider_id == "backup"
    assert result.text == "backup-ok"
    assert result.selected_model_id == "test-model"
    assert result.actual_model_id == "backup-actual"
    assert result.fallback_used is True
    assert "network" in (result.fallback_reason or "")
    assert calls["primary"] == 2  # bounded retry on the retryable connection drop
    assert calls["backup"] == 1
    kinds = [(kind, data.get("kind")) for kind, data in events]
    assert ("provider_failed", "network") in kinds
    assert any(kind == "provider_retry" for kind, _ in events)
    assert any(kind == "fallback_selected" for kind, _ in events)
    assert any(kind == "provider_succeeded" for kind, _ in events)


@pytest.mark.asyncio
async def test_tpm_rate_limit_falls_back_after_bounded_evidence() -> None:
    calls = {"limited": 0, "backup": 0}

    async def limited(request: httpx.Request) -> httpx.Response:
        calls["limited"] += 1
        return httpx.Response(
            429,
            headers={"Retry-After": "7"},
            json={"error": {"message": "Rate limit reached for tokens per minute (TPM)", "type": "tokens"}},
            request=request,
        )

    async def backup(request: httpx.Request) -> httpx.Response:
        calls["backup"] += 1
        return httpx.Response(200, json=_ok_completion("tpm-fallback", "backup-actual"))

    router = ModelRouter(
        _settings(
            _router_config("limited", priority=1),
            _router_config("backup", priority=50),
        )
    )
    router.providers["limited"].transport = httpx.MockTransport(limited)
    router.providers["backup"].transport = httpx.MockTransport(backup)
    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "hello")], stream=False),
        on_event=on_event,
    )

    assert result.provider_id == "backup"
    assert result.fallback_reason and "rate_limited" in result.fallback_reason
    assert result.fallback_reason and "7" in result.fallback_reason
    assert calls["limited"] == 1  # 429 with Retry-After does not spam retries
    assert calls["backup"] == 1
    failed = [data for kind, data in events if kind == "provider_failed"]
    assert failed and failed[0]["kind"] == "rate_limited"


def test_cancel_stops_active_delegate_and_marks_mission_cancelled(tmp_path: Path) -> None:
    from xgpt_os.schemas import MissionCreate

    state = tmp_path / "state"
    database = Database(state / "xgpt.db")
    database.initialize()
    cancelled_calls: list[str] = []

    class _Tools:
        def cancel_mission(self, mission_id: str) -> bool:
            cancelled_calls.append(mission_id)
            return True

    class _HangingRouter:
        def __init__(self) -> None:
            self.started = asyncio.Event()

        async def run(self, request: Any, **kwargs: Any) -> Any:
            self.started.set()
            await asyncio.sleep(60)
            raise AssertionError("mission was not cancelled")

    async def scenario() -> None:
        router = _HangingRouter()
        manager = MissionManager(
            database,
            router=router,  # type: ignore[arg-type]
            memory=None,  # type: ignore[arg-type]
            settings=Settings(environment="test", data_dir=state),
            workspace_tools=_Tools(),  # type: ignore[arg-type]
        )
        mission = await manager.create(MissionCreate(intent="سلام"))
        mission_id = str(mission["id"])
        await asyncio.wait_for(router.started.wait(), timeout=3)
        task = manager._tasks[mission_id]
        assert task.done() is False
        assert await manager.cancel(mission_id) is True
        assert task.cancelled() or task.done()
        current = database.get_mission(mission_id)
        assert current is not None and current["status"] == "cancelled"
        assert current["failure_reason"] == "Cancelled by user"
        assert any(
            row["event_type"] == "mission_cancelled"
            for row in database.list_events(mission_id)
        )
        assert cancelled_calls == [mission_id]

    asyncio.run(scenario())


def test_workspace_baseline_survives_abrupt_stop_and_rolls_back_after_restart(
    tmp_path: Path,
) -> None:
    project = _make_repo_clone(tmp_path)
    state = tmp_path / "state"
    before = WorkspaceTools(tmp_path / "workspace", state, project_root=project)
    assert before.begin_baseline("m-abrupt", scope="project")["status"] == "captured"
    (project / "Core" / "xgpt_os" / "module.py").write_text(
        "def add(a, b):\n    return 0\n", encoding="utf-8"
    )
    (project / "Core" / "xgpt_os" / "orphan.py").write_text("ORPHAN = 1\n", encoding="utf-8")
    # Simulate an abrupt stop with no rollback/cleanup call at all.

    after = WorkspaceTools(tmp_path / "workspace", state, project_root=project)
    recovered = after.change_summary("m-abrupt", scope="project")
    assert recovered["available"] is True
    assert recovered["status"] == "changed"
    assert {item["path"] for item in recovered["changed_files"]} >= {
        "Core/xgpt_os/module.py",
        "Core/xgpt_os/orphan.py",
    }
    rolled = after.rollback_baseline("m-abrupt", scope="project")
    assert rolled["status"] == "rolled_back"
    assert (project / "Core" / "xgpt_os" / "module.py").read_text(encoding="utf-8") == (
        "def add(a, b):\n    return a + b\n"
    )
    assert not (project / "Core" / "xgpt_os" / "orphan.py").exists()


def test_service_restart_marks_running_missions_interrupted(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from xgpt_os.app import create_app

    settings = Settings(environment="test", data_dir=tmp_path / "state")
    first = create_app(settings, pairing_code="test-pairing-code-92")
    with TestClient(first) as client:
        assert client.get("/api/v1/health").status_code == 200
    database = first.state.database
    database.create_mission(_mission_record("m-left-running", status="running"))
    assert database.get_mission("m-left-running")["status"] == "running"

    # A fresh Core process over the same data dir runs startup recovery.
    second = create_app(settings, pairing_code="test-pairing-code-92")
    with TestClient(second) as client:
        assert client.get("/api/v1/health").status_code == 200
        recovered = second.state.database.get_mission("m-left-running")
        assert recovered is not None
        assert recovered["status"] == "interrupted"
        assert "restarted" in (recovered["failure_reason"] or "")
        # A stale running task is gone, so the manager can still list missions.
        assert second.state.mission_manager.get("m-left-running")["status"] == "interrupted"


def test_telemetry_endpoint_requires_session_and_returns_backend_truth(
    app_factory: Any,
) -> None:
    import time

    from fastapi.testclient import TestClient

    app = app_factory()
    with TestClient(app) as client:
        unauthorized = client.get("/api/v1/missions/not-owned/telemetry")
        assert unauthorized.status_code == 401
        pair = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": "http://testserver"},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert pair.status_code == 200
        csrf = client.cookies.get("xgpt_csrf")
        assert csrf
        headers = {"Origin": "http://testserver", "X-CSRF-Token": csrf}
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "لطفاً یک پاسخ بده"},
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]

        deadline = time.monotonic() + 8.0
        body: dict[str, Any] = {}
        while time.monotonic() < deadline:
            response = client.get(f"/api/v1/missions/{mission_id}/telemetry")
            assert response.status_code == 200, response.text
            body = response.json()
            if body["telemetry"]["status"] in {"failed", "blocked_provider"}:
                break
            time.sleep(0.05)
        telemetry = body["telemetry"]
        assert telemetry["mission_id"] == mission_id
        assert telemetry["status"] == "blocked_provider"
        assert telemetry["execution_status"] == "FAILED"
        assert isinstance(telemetry["timeline"], list)
        assert telemetry["timeline"]
        assert telemetry["provider_health"]["state"] == "NOT_CONFIGURED"
        assert isinstance(telemetry["provider_health"]["providers"], list)
        assert telemetry["model"]["selected_model_id"] is None
        assert body["runtime_health"]["status"] == "ok"
        assert body["runtime_health"]["database"] is True
        assert body["runtime_health"]["started_at"]
