"""Mission 18: one canonical workspace, first-launch readiness, supervision."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient


def _pair(client: TestClient) -> dict[str, str]:
    paired = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert paired.status_code == 200, paired.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def _wait_prompt(app: Any, session_id: str, timeout: float = 8.0) -> str:
    import time

    session = app.state.shell_service.sessions.get(session_id)
    assert session is not None
    cursor = 0
    collected = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cursor, text, _reset = session.read_since(cursor)
        collected += text
        if "$ " in collected:
            return collected
        time.sleep(0.03)
    raise AssertionError(f"no shell prompt; output={collected!r}")


def _wait_output(app: Any, session_id: str, needle: str, timeout: float = 8.0) -> str:
    import time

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
    raise AssertionError(f"{needle!r} never appeared; output={collected!r}")


def test_workspace_endpoint_requires_session_and_is_the_single_root(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    with TestClient(app) as local:
        assert local.get("/api/v1/workspace").status_code == 401
    with TestClient(app) as local:
        headers = _pair(local)
        shell_root = app.state.shell_service.workspace_path()
        assert app.state.workspace_tools.root == shell_root.resolve()
        assert shell_root == app.state.settings.workspace_dir
        assert shell_root.resolve().is_relative_to(app.state.settings.data_dir.resolve())

        # Secret and database-looking files stay hidden from the safe listing.
        (shell_root / ".env").write_text("SECRET=1\n", encoding="utf-8")
        (shell_root / "xgpt.sqlite3").write_text("db", encoding="utf-8")
        (shell_root / "visible.txt").write_text("hello\n", encoding="utf-8")

        response = local.get("/api/v1/workspace", headers=headers)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["shared"] is True
        assert payload["workspace"] == str(shell_root)
        assert payload["ai_root"] == str(shell_root.resolve())
        names = {entry["name"] for entry in payload["entries"]}
        assert "visible.txt" in names
        assert ".env" not in names
        assert "xgpt.sqlite3" not in names

        system = local.get("/api/v1/system", headers=headers).json()
        assert system["execution_gateway"]["shell_exec"]["workspace"] == str(shell_root)


def test_ai_file_write_lands_in_the_shared_terminal_workspace(
    app_factory: Any,
) -> None:
    app = app_factory(
        settings={"enable_shell_exec": True, "enable_terminal_sessions": True}
    )
    with TestClient(app) as client:
        headers = _pair(client)
        params = {"path": "shared-note.txt", "content": "AI_WROTE_18\n"}

        pending = client.post(
            "/api/v1/actions/workspace.file.write/execute",
            headers=headers,
            json={"params": params},
        )
        assert pending.status_code == 200, pending.text
        assert pending.json()["status"] == "approval_required", pending.text
        approval_id = pending.json()["approval_id"]

        approved = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={"action_id": "workspace.file.write", "params": params},
        )
        assert approved.status_code == 200, approved.text

        executed = client.post(
            "/api/v1/actions/workspace.file.write/execute",
            headers=headers,
            json={"params": params, "approval_id": approval_id},
        )
        assert executed.status_code == 200, executed.text
        body = executed.json()
        assert body["status"] == "executed", body
        assert body["result"]["path"] == "shared-note.txt"

        workspace = app.state.shell_service.workspace_path()
        assert (workspace / "shared-note.txt").read_text(encoding="utf-8") == "AI_WROTE_18\n"
        assert app.state.workspace_tools.root == workspace.resolve()

        # The human PTY sees the same file without any copy or sync step.
        opened = client.post("/api/v1/shell/sessions", headers=headers, json={})
        assert opened.status_code == 200, opened.text
        session_id = opened.json()["session"]["id"]
        try:
            _wait_prompt(app, session_id)
            sent = client.post(
                f"/api/v1/shell/sessions/{session_id}/input",
                headers=headers,
                json={"data": "cat shared-note.txt\n"},
            )
            assert sent.status_code == 200, sent.text
            assert "AI_WROTE_18" in _wait_output(app, session_id, "AI_WROTE_18")
        finally:
            client.delete(f"/api/v1/shell/sessions/{session_id}", headers=headers)

        listing = client.get("/api/v1/workspace", headers=headers).json()
        assert any(entry["name"] == "shared-note.txt" for entry in listing["entries"])


def test_runtime_supervisor_reports_real_readiness_without_mutation(
    app_factory: Any,
) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/v1/runtime/supervisor").status_code == 401
    with TestClient(app) as client:
        headers = _pair(client)
        first = client.get("/api/v1/runtime/supervisor", headers=headers)
        assert first.status_code == 200, first.text
        payload = first.json()
        assert payload["service"] == "xgpt-os"
        assert payload["state"] in {"READY", "NOT_READY"}
        assert payload["ready"] is True, payload
        by_id = {check["id"]: check for check in payload["checks"]}
        assert by_id["workspace"]["status"] == "PASS"
        assert by_id["database"]["status"] == "PASS"
        assert by_id["bind"]["status"] == "PASS"
        assert payload["bootstrap"]["read_only_checks"] is True
        assert payload["workspace"] == str(app.state.settings.workspace_dir)

        # Repeating the read must return the same state and create nothing.
        before = sorted(path.name for path in Path(payload["workspace"]).iterdir())
        second = client.get("/api/v1/runtime/supervisor", headers=headers)
        assert second.status_code == 200
        after = sorted(path.name for path in Path(payload["workspace"]).iterdir())
        assert after == before


def test_debian_first_linux_runtime_contract(tmp_path: Path, monkeypatch: Any) -> None:
    from xgpt_os.device.environment import DEFAULT_DISTRO, EnvironmentManager

    assert DEFAULT_DISTRO == "debian"
    prefix = tmp_path / "com.termux" / "usr"
    prefix.mkdir(parents=True)

    def manager(proot: bool = True) -> EnvironmentManager:
        return EnvironmentManager(
            tmp_path / "data",
            prefix=prefix,
            home=tmp_path,
            which=lambda name: "/fake/bin/proot-distro" if name == "proot-distro" and proot else None,
        )

    # Termux without proot-distro: first step is the approval-gated bootstrap.
    missing = manager(proot=False)
    plan = missing.linux_runtime_plan()
    assert plan["strategy"] == "debian-first-two-plane"
    assert plan["preferred_distro"] == "debian"
    assert plan["profile"] == "debian-prereq-missing"
    assert plan["ready"] is False
    assert plan["next_action"] == "bootstrap"

    # proot-distro exists but Debian is not installed: install Debian next.
    pending = manager()
    plan = pending.linux_runtime_plan()
    assert plan["profile"] == "debian-proot-pending"
    assert plan["next_action"] == "install"

    # Installed Debian is reported as ready real Linux, not claimed as current process.
    (pending.rootfs_dir() / "debian").mkdir(parents=True)
    plan = pending.linux_runtime_plan()
    assert plan["profile"] == "debian-proot"
    assert plan["distro"] == "debian"
    assert plan["ready"] is True
    assert plan["real_linux_available"] is True
    assert plan["current_process_linux"] is False
    assert plan["next_action"] is None

    # Standalone capsule must never label its embedded Python runtime as Linux.
    monkeypatch.setenv("XGPT_CAPSULE", "1")
    capsule = manager(proot=False)
    plan = capsule.linux_runtime_plan()
    assert plan["profile"] == "capsule-android"
    assert plan["ready"] is False
    assert plan["next_action"] == "capsule-bridge"
    assert plan["blockers"]
    assert plan["evidence"]["capsule"] is True
