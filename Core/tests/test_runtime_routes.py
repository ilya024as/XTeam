"""Runtime control routes: POST /runtime/start and /runtime/stop must be honest.

These tests stub the supervisor report instead of calling a real supervisor and
assert the typed contract the TypeScript client reads: start maps to "up", stop
maps to "down", and the answer carries the real outcome — a failed supervisor
command must never arrive as "started".
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from xgpt_os.runtime import ServiceActionResult


def _report(action: str, ok: bool = True, reason: str = "ok") -> ServiceActionResult:
    return ServiceActionResult(
        ok=ok,
        action=action,
        manager="runit",
        reason=reason,
        returncode=0 if ok else None,
    )


def test_runtime_start_calls_service_action_up(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    calls: list[tuple[str, str]] = []

    def fake_report(action: str, name: str = "xgpt") -> ServiceActionResult:
        calls.append((action, name))
        return _report(action)

    import xgpt_os.api.routes.system as system_module

    monkeypatch.setattr(system_module, "service_action_report", fake_report)

    headers = authenticated()
    response = client.post("/api/v1/runtime/start", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "started"
    assert body["detail"] == "service_action.up.ok"
    assert calls == [("up", "xgpt")]


def test_runtime_stop_calls_service_action_down(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    calls: list[tuple[str, str]] = []

    def fake_report(action: str, name: str = "xgpt") -> ServiceActionResult:
        calls.append((action, name))
        return _report(action)

    import xgpt_os.api.routes.system as system_module

    monkeypatch.setattr(system_module, "service_action_report", fake_report)

    headers = authenticated()
    response = client.post("/api/v1/runtime/stop", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "stopped"
    assert body["detail"] == "service_action.down.ok"
    assert calls == [("down", "xgpt")]


def test_runtime_start_requires_session(client: TestClient) -> None:
    response = client.post("/api/v1/runtime/start")
    assert response.status_code in (401, 403)


def test_runtime_stop_requires_session(client: TestClient) -> None:
    response = client.post("/api/v1/runtime/stop")
    assert response.status_code in (401, 403)


def test_runtime_start_reports_a_failed_supervisor_command(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    """The old route hardcoded a success detail; a failing `sv up` said started."""
    monkeypatch.setattr(
        "xgpt_os.api.routes.system.service_action_report",
        lambda action, name="xgpt": _report(action, ok=False, reason="exit:1"),
    )
    headers = authenticated()
    response = client.post("/api/v1/runtime/start", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert body["detail"] == "service_action.up.exit:1"


def test_runtime_stop_reports_an_unmanaged_runtime(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        "xgpt_os.api.routes.system.service_action_report",
        lambda action, name="xgpt": _report(action, ok=False, reason="unmanaged"),
    )
    headers = authenticated()
    response = client.post("/api/v1/runtime/stop", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert body["detail"] == "service_action.down.unmanaged"


def test_runtime_restart_reports_a_queued_restart_not_a_finished_one(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    """The old design had no restart at all; the trap was a stop button on the
    page served by the runtime it stops. A restart is safe because it returns,
    but it kills the process serving this request, so the only truthful answer
    is "restarting" — the client must confirm with health."""

    calls: list[tuple[str, str]] = []

    def fake_schedule(action: str = "restart", name: str = "xgpt", **_kw: Any) -> Any:
        calls.append((action, name))
        from xgpt_os.runtime import ScheduledServiceAction

        return ScheduledServiceAction(True, action, "runit", "scheduled", 1.5)

    monkeypatch.setattr(
        "xgpt_os.api.routes.system.schedule_service_action", fake_schedule
    )
    headers = authenticated()
    response = client.post("/api/v1/runtime/restart", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "restarting"
    assert body["status"] != "restarted"
    assert body["detail"] == "service_action.restart.scheduled"
    assert calls == [("restart", "xgpt")]


def test_runtime_restart_requires_session(client: TestClient) -> None:
    response = client.post("/api/v1/runtime/restart")
    assert response.status_code in (401, 403)


def test_runtime_restart_reports_an_unmanaged_runtime(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        "xgpt_os.api.routes.system.schedule_service_action",
        lambda action="restart", name="xgpt", **_kw: __import__(
            "xgpt_os.runtime", fromlist=["ScheduledServiceAction"]
        ).ScheduledServiceAction(False, action, "none", "unmanaged"),
    )
    headers = authenticated()
    response = client.post("/api/v1/runtime/restart", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert body["detail"] == "service_action.restart.unmanaged"


def test_runtime_start_and_stop_write_attributable_audit_rows(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    """Every lifecycle action must leave a trail: the 2026-12-14 outage was
    28 minutes of silent `sv down` with no audit row and no way to tell who
    asked for it."""

    monkeypatch.setattr(
        "xgpt_os.api.routes.system.service_action_report",
        lambda action, name="xgpt": _report(action),
    )
    headers = authenticated()
    assert client.post("/api/v1/runtime/start", headers=headers).status_code == 200
    assert client.post("/api/v1/runtime/stop", headers=headers).status_code == 200

    rows = {
        row["action"]: row
        for row in client.app.state.database.list_audit(50)
        if str(row["action"]).startswith("system.runtime.")
    }
    assert rows["system.runtime.start"]["decision"] == "ALLOW"
    assert rows["system.runtime.stop"]["decision"] == "ALLOW"
    assert "service_action.up.ok" in rows["system.runtime.start"]["details_json"]
    assert "service_action.down.ok" in rows["system.runtime.stop"]["details_json"]


def test_a_failed_lifecycle_action_is_audited_as_denied(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        "xgpt_os.api.routes.system.service_action_report",
        lambda action, name="xgpt": _report(action, ok=False, reason="exit:1"),
    )
    headers = authenticated()
    response = client.post("/api/v1/runtime/start", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "failed"

    rows = [
        row
        for row in client.app.state.database.list_audit(50)
        if row["action"] == "system.runtime.start"
    ]
    assert rows and rows[-1]["decision"] == "DENY"
    assert "service_action.up.exit:1" in rows[-1]["details_json"]


def test_runtime_restart_is_audited(
    client: TestClient, authenticated: Any, monkeypatch: Any
) -> None:
    from xgpt_os.runtime import ScheduledServiceAction

    monkeypatch.setattr(
        "xgpt_os.api.routes.system.schedule_service_action",
        lambda action="restart", name="xgpt", **_kw: ScheduledServiceAction(
            True, action, "runit", "scheduled", 1.5
        ),
    )
    headers = authenticated()
    response = client.post("/api/v1/runtime/restart", headers=headers)
    assert response.status_code == 200

    rows = [
        row
        for row in client.app.state.database.list_audit(50)
        if row["action"] == "system.runtime.restart"
    ]
    assert rows and rows[-1]["decision"] == "ALLOW"
    assert "service_action.restart.scheduled" in rows[-1]["details_json"]
