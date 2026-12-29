"""Mission 17 runtime integration: AI tool → real PTY → AI read-back.

The chain is intentionally end-to-end through the authenticated HTTP API:

1. a mission's model tool call creates a real file in the shell workspace; the
   write command is classified MEDIUM so it must stop at one-use approval;
2. after owner approval, the real interactive PTY terminal reads the file and
   modifies it with a real shell command;
3. the mission resumes only after the terminal change and its model tool call
   reads the updated content back into the tool evidence.

No fake filesystem, no canned shell result, and no live database are used.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.providers.router import GatewayResult

ORIGINAL = "AI_ORIGINAL_17"
UPDATED = "TERMINAL_UPDATED_17"
FILENAME = "roundtrip.txt"


def _pair(client: TestClient) -> dict[str, str]:
    paired = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert paired.status_code == 200, paired.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}


def _tool_call_result(name: str, args: dict[str, Any]) -> GatewayResult:
    return GatewayResult(
        text="",
        provider_id="fake",
        model_id="fake-model",
        route_key="fake",
        tool_calls=(
            {
                "id": "call_roundtrip",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            },
        ),
    )


class GatedToolRouter:
    """Replay mission turns, pausing before turn 2 until the terminal is done."""

    def __init__(self, results: list[GatewayResult], *, gate_second: bool = True):
        self.results = list(results)
        self.gate_second = gate_second
        self.gate = threading.Event()
        self.second_started = threading.Event()
        self.calls: list[Any] = []

    async def run(
        self,
        request: Any,
        *,
        on_event: Any = None,
        on_delta: Any = None,
        on_reasoning: Any = None,
    ) -> GatewayResult:
        self.calls.append(request)
        call_number = len(self.calls)
        if call_number == 2 and self.gate_second:
            self.second_started.set()
            await asyncio.to_thread(self.gate.wait, 15.0)
            if not self.gate.is_set():
                raise AssertionError("terminal phase never released the mission")
        result = self.results[call_number - 1]
        if on_delta is not None and result.text:
            await on_delta(result.text)
        return result

    def aggregate_state(self) -> str:
        return "AVAILABLE"


def _wait_mission(
    client: TestClient,
    headers: dict[str, str],
    mission_id: str,
    statuses: set[str],
    timeout: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    mission: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/missions/{mission_id}", headers=headers)
        assert response.status_code == 200, response.text
        mission = response.json()["mission"]
        if mission["status"] in statuses:
            return mission
        time.sleep(0.05)
    raise AssertionError(
        f"mission did not reach {sorted(statuses)}; last status={mission.get('status')!r}"
    )


def _wait_output(app: Any, session_id: str, needle: str, timeout: float = 8.0) -> str:
    session = app.state.shell_service.sessions.get(session_id)
    assert session is not None
    cursor = 0
    collected = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cursor, text, _reset = session.read_since(cursor)
        collected += text
        if needle in collected:
            return collected
        time.sleep(0.03)
    raise AssertionError(f"{needle!r} never appeared; terminal output={collected!r}")


def _wait_prompt(
    app: Any, session_id: str, *, count: int = 1, timeout: float = 10.0
) -> str:
    session = app.state.shell_service.sessions.get(session_id)
    assert session is not None
    cursor = 0
    collected = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cursor, text, _reset = session.read_since(cursor)
        collected += text
        if collected.count("$ ") >= count:
            return collected
        time.sleep(0.03)
    raise AssertionError(
        f"terminal did not print prompt #{count}; output={collected!r}"
    )


def _wait_file(path: Path, expected: str, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    seen = ""
    while time.monotonic() < deadline:
        if path.is_file():
            seen = path.read_text(encoding="utf-8")
            if seen == expected:
                return
        time.sleep(0.03)
    raise AssertionError(f"{path} content never became {expected!r}; last={seen!r}")


def _mission_tool_messages(
    client: TestClient, headers: dict[str, str], mission_id: str
) -> list[str]:
    response = client.get(f"/api/v1/missions/{mission_id}/messages", headers=headers)
    assert response.status_code == 200, response.text
    return [
        str(message.get("content", ""))
        for message in response.json()["messages"]
        if message.get("role") == "tool"
    ]


def test_ai_create_terminal_read_modify_ai_read_updated_file(
    app_factory: Any,
) -> None:
    app = app_factory(
        settings={"enable_shell_exec": True, "enable_terminal_sessions": True}
    )
    router = GatedToolRouter(
        [
            _tool_call_result(
                "termux.shell.exec",
                {"command": f"printf '{ORIGINAL}\\n' > {FILENAME}"},
            ),
            _tool_call_result(
                "termux.shell.exec", {"command": f"cat {FILENAME}"}
            ),
            GatewayResult(
                text="فایل ساخته، با ترمینال ویرایش و سپس محتوای تازه خوانده شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ]
    )
    app.state.mission_manager.router = router
    workspace = app.state.shell_service.workspace_path()
    target = workspace / FILENAME

    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "یک فایل بساز و بعد از ویرایش ترمینال بخوانش"},
        )
        assert created.status_code in {200, 202}, created.text
        mission_id = created.json()["mission"]["id"]

        pending = _wait_mission(client, headers, mission_id, {"awaiting_review"})
        pending_tool = pending.get("pending_tool")
        assert pending_tool is not None, pending
        assert pending_tool["action_id"] == "termux.shell.exec"
        # A write command must never have executed before approval.
        assert not target.exists()

        approved = client.post(
            f"/api/v1/missions/{mission_id}/approve-tool", headers=headers
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approved"] is True
        assert approved.json()["resumed"] is True

        _wait_file(target, f"{ORIGINAL}\n")
        assert router.second_started.wait(timeout=10.0), "mission did not resume"

        # The human terminal is a real PTY inside the same shell workspace.
        opened = client.post(
            "/api/v1/shell/sessions", headers=headers, json={}
        )
        assert opened.status_code == 200, opened.text
        session_id = opened.json()["session"]["id"]
        try:
            _wait_prompt(app, session_id, count=1)
            read_input = client.post(
                f"/api/v1/shell/sessions/{session_id}/input",
                headers=headers,
                json={"data": f"cat {FILENAME}\n"},
            )
            assert read_input.status_code == 200, read_input.text
            terminal_read = _wait_output(app, session_id, ORIGINAL)
            assert ORIGINAL in terminal_read

            modify_input = client.post(
                f"/api/v1/shell/sessions/{session_id}/input",
                headers=headers,
                json={"data": f"printf '{UPDATED}\\n' > {FILENAME}\n"},
            )
            assert modify_input.status_code == 200, modify_input.text
            _wait_file(target, f"{UPDATED}\n")

            router.gate.set()
            finished = _wait_mission(
                client,
                headers,
                mission_id,
                {"completed", "failed", "needs_tool_execution", "cancelled"},
            )
            assert finished["status"] == "completed", finished
            assert finished["failure_reason"] is None

            tool_messages = _mission_tool_messages(client, headers, mission_id)
            assert len(tool_messages) >= 2
            read_back = [text for text in tool_messages if UPDATED in text]
            assert read_back, tool_messages
            assert '"status": "executed"' in read_back[-1]

            history = client.get(
                f"/api/v1/missions/{mission_id}/event-history", headers=headers
            )
            assert history.status_code == 200, history.text
            events = history.json()["events"]
            assert any(
                event["event_type"] == "approval_applied" for event in events
            )
            executed = [
                event
                for event in events
                if event["event_type"] == "tool_result"
                and event.get("data", {}).get("status") == "executed"
            ]
            assert len(executed) >= 2
        finally:
            router.gate.set()
            closed = client.delete(
                f"/api/v1/shell/sessions/{session_id}", headers=headers
            )
            assert closed.status_code == 200, closed.text
            assert closed.json()["closed"] is True

    # The file survives only in the isolated test workspace, never the repo.
    assert target.resolve().is_relative_to(workspace.resolve())
    assert target.read_text(encoding="utf-8") == f"{UPDATED}\n"


def test_health_runtime_identity_and_workspace_are_consistent(
    app_factory: Any,
) -> None:
    app = app_factory(
        settings={"enable_shell_exec": True, "enable_terminal_sessions": True}
    )
    with TestClient(app) as client:
        health_response = client.get("/api/v1/health")
        assert health_response.status_code == 200
        health = health_response.json()
        assert health["status"] == "ok"
        assert health["pid"] == os.getpid()
        assert health["port"] == app.state.settings.port
        assert isinstance(health["supervisor"], dict)

        headers = _pair(client)
        runtime_response = client.get("/api/v1/runtime", headers=headers)
        assert runtime_response.status_code == 200, runtime_response.text
        runtime = runtime_response.json()
        assert runtime["pid"] == health["pid"]
        assert runtime["port"] == health["port"]
        assert runtime["state"] in {"RUNNING", "DEGRADED"}

        system_response = client.get("/api/v1/system", headers=headers)
        assert system_response.status_code == 200, system_response.text
        system = system_response.json()
        assert system["runtime"]["pid"] == health["pid"]
        assert system["api"]["state"] == "SERVING"
        assert system["database"]["state"] == "AVAILABLE"

        workspace_response = client.get("/api/v1/shell/workspace", headers=headers)
        assert workspace_response.status_code == 200
        workspace = Path(workspace_response.json()["workspace"])
        assert workspace == app.state.shell_service.workspace_path()
        assert workspace.is_dir()
        assert workspace.resolve().is_relative_to(
            app.state.settings.data_dir.resolve()
        )
        assert (
            system["execution_gateway"]["shell_exec"]["workspace"]
            == str(workspace)
        )

        # The terminal cannot escape its workspace even with an explicit cwd.
        outside = client.post(
            "/api/v1/shell/sessions", headers=headers, json={"cwd": "/"}
        )
        assert outside.status_code == 400


def test_mission_shell_process_is_owned_and_cancelled_by_mission(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    router = GatedToolRouter(
        [
            _tool_call_result(
                "termux.shell.exec", {"command": "sleep 5"}
            ),
            GatewayResult(
                text="پروسهٔ آزمایشی متوقف شد.",
                provider_id="fake",
                model_id="fake-model",
                route_key="fake",
            ),
        ],
        gate_second=False,
    )
    app.state.mission_manager.router = router

    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "یک دستور کوتاه اجرا کن"},
        )
        assert created.status_code in {200, 202}, created.text
        mission_id = created.json()["mission"]["id"]

        service = app.state.shell_service
        active: Any = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            with service._active_lock:
                active = service._active.get(mission_id)
                if active is not None and active.process is not None:
                    break
            time.sleep(0.02)
        assert active is not None and active.process is not None, (
            "mission shell process was never registered"
        )
        process = active.process
        assert process.poll() is None
        assert process.pid > 0

        stat = Path(f"/proc/{process.pid}/stat").read_text(encoding="utf-8")
        fields = stat.rsplit(")", 1)[1].split()
        parent_pid = int(fields[1])
        assert parent_pid == os.getpid(), (
            f"shell child {process.pid} is owned by {parent_pid}, not this runtime"
        )
        cmdline = Path(f"/proc/{process.pid}/cmdline").read_bytes().replace(
            b"\x00", b" "
        )
        assert b"sleep 5" in cmdline

        assert service.cancel_mission(mission_id) is True
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and process.poll() is None:
            time.sleep(0.03)
        assert process.poll() is not None, "cancel did not terminate the child"

        finished = _wait_mission(
            client,
            headers,
            mission_id,
            {"completed", "failed", "needs_tool_execution", "cancelled"},
        )
        assert finished["status"] in {"completed", "failed", "cancelled"}
