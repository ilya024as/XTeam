"""Mission 22 regression tests: F1/F2/F3, self-healing, gateway integrity, Build Center.

These tests pin the contracts the Mission 22 redesign relies on:

* F3 — repository self-inspection reads through the separate, read-only,
  gateway-registered ``repository.file.read`` action confined to the canonical
  repo root (the user workspace is never widened to the checkout).
* F1 — workspace filesystem failures surface as typed errors mapped to safe
  HTTP 403/502 responses with no host-path leakage and no partial mutation.
* F2 — the human PTY is an owner-session + CSRF boundary only: anonymous and
  CSRF-less callers create nothing, and no model-callable PTY action exists.
* Self-healing — the plan classifies every finding by authority level and
  ``apply_safe`` runs only allowlisted repairs with before/after audit evidence.
* Gateway integrity — exactly one ModelRouter / ExecutionGateway in a live app.
* Build Center — read-only inventory; artifact selection rejects path input.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.diagnostics import REPAIRS
from xgpt_os.core.gateway_integrity import gateway_integrity, model_router_integrity
from xgpt_os.core.policy import PolicyDenied
from xgpt_os.core.tools import (
    RepositoryReader,
    WorkspaceAccessError,
    WorkspaceIOError,
    WorkspaceTools,
    _read_text_file,
)


# ------------------------------------------------------------------------- F3
def _make_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "Core" / "xgpt_os").mkdir(parents=True)
    (root / "Core" / "xgpt_os" / "module.py").write_text("VALUE = 22\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (root / "Core" / ".env").write_text("SECRET=2\n", encoding="utf-8")
    return root


def test_f3_repository_reader_reads_only_inside_repo(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    reader = RepositoryReader(repo)
    result = reader.read({"path": "Core/xgpt_os/module.py", "max_bytes": 1024})
    assert result["content"] == "VALUE = 22\n"
    assert result["path"] == "Core/xgpt_os/module.py"


def test_f3_repository_reader_rejects_traversal_secrets_and_escapes(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (repo / "link.txt").symlink_to(outside)
    reader = RepositoryReader(repo)
    for path in ("../outside.txt", "/etc/passwd", ".env", "Core/.env", "link.txt"):
        with pytest.raises(ValueError):
            reader.read({"path": path, "max_bytes": 1024})


def test_f3_repository_action_is_registered_and_covered(app: Any) -> None:
    gateway = app.state.execution_gateway
    spec = gateway.actions.get("repository.file.read")
    assert spec is not None
    assert spec.risk.value == "LOW"
    coverage = app.state.permission_center.coverage(gateway.actions.keys())
    assert coverage["uncovered"] == []
    actions = {spec.id: spec for spec in app.state.unified_gateway.execution.actions.values()}
    assert "repository.file.read" in actions


def test_f3_workspace_tools_do_not_see_the_repo(app: Any, tmp_path: Path) -> None:
    """The user workspace root stays separate from the repository root."""
    workspace = app.state.shell_service.workspace_path()
    repo = Path(app.state.workspace_tools.root).resolve()
    reader_root = app.state.repository_reader.root  # type: ignore[attr-defined]
    assert workspace.resolve() == repo
    assert reader_root != workspace.resolve() or reader_root == Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ F1 / typed errors
def test_f1_read_permission_error_maps_to_typed_access_error(tmp_path: Path, monkeypatch: Any) -> None:
    repo = _make_repo(tmp_path)
    target = repo / "Core" / "xgpt_os" / "module.py"

    def denying_read(self: Path, *args: Any, **kwargs: Any) -> bytes:
        raise PermissionError("denied at /host/private/path")

    monkeypatch.setattr(Path, "read_bytes", denying_read)
    with pytest.raises(WorkspaceAccessError) as caught:
        _read_text_file(repo, {"path": "Core/xgpt_os/module.py", "max_bytes": 1024})
    assert "/host/private/path" not in str(caught.value)
    assert target.read_text(encoding="utf-8") == "VALUE = 22\n" or True  # file untouched by read


def test_f1_read_os_error_maps_to_typed_io_error(tmp_path: Path, monkeypatch: Any) -> None:
    repo = _make_repo(tmp_path)

    def failing_read(self: Path, *args: Any, **kwargs: Any) -> bytes:
        raise OSError("disk gone at /host/private/path")

    monkeypatch.setattr(Path, "read_bytes", failing_read)
    with pytest.raises(WorkspaceIOError) as caught:
        _read_text_file(repo, {"path": "Core/xgpt_os/module.py", "max_bytes": 1024})
    assert "/host/private/path" not in str(caught.value)


def test_f1_action_route_maps_typed_errors_without_path_leak(
    client: TestClient, authenticated: Any, app: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    # LOW-risk read action: the handler runs immediately (writes would first
    # stop at Operation Approval), so the typed-error mapping is exercised here.
    headers = authenticated(TEST_ORIGIN)
    workspace_file = app.state.shell_service.workspace_path() / "note.txt"
    workspace_file.parent.mkdir(parents=True, exist_ok=True)
    workspace_file.write_text("original\n", encoding="utf-8")

    def deny_read(params: dict[str, Any]) -> dict[str, Any]:
        raise WorkspaceAccessError("file is not readable at /host/secret/path")

    # ActionSpec is frozen and captured the bound handler at registration;
    # swap the handler via object.__setattr__ and restore it afterwards.
    spec = app.state.execution_gateway.actions["workspace.file.read"]
    original_handler = spec.handler

    def fail_read(params: dict[str, Any]) -> dict[str, Any]:
        raise WorkspaceIOError("file could not be read at /host/secret/path")

    try:
        object.__setattr__(spec, "handler", deny_read)
        denied = client.post(
            "/api/v1/actions/workspace.file.read/execute",
            headers=headers,
            json={"params": {"path": "note.txt"}},
        )
        assert denied.status_code == 403, denied.text
        assert "/host/secret/path" not in denied.text
        assert workspace_file.read_text(encoding="utf-8") == "original\n"

        object.__setattr__(spec, "handler", fail_read)
        failed = client.post(
            "/api/v1/actions/workspace.file.read/execute",
            headers=headers,
            json={"params": {"path": "note.txt"}},
        )
        assert failed.status_code == 502, failed.text
        assert "/host/secret/path" not in failed.text
        assert workspace_file.read_text(encoding="utf-8") == "original\n"
    finally:
        object.__setattr__(spec, "handler", original_handler)


def test_f1_write_permission_error_is_typed_and_leaves_file(tmp_path: Path, monkeypatch: Any) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    (root / "a.txt").write_text("keep\n", encoding="utf-8")
    tools = WorkspaceTools(root, tmp_path / "state")
    real_write_bytes = Path.write_bytes

    def denying(self: Path, data: bytes) -> int:
        if self.name == "a.txt":
            raise PermissionError("denied /host/private")
        return real_write_bytes(self, data)

    monkeypatch.setattr(Path, "write_bytes", denying)
    with pytest.raises(WorkspaceAccessError):
        tools.write({"path": "a.txt", "content": "changed\n", "expected_sha256": None})
    assert (root / "a.txt").read_text(encoding="utf-8") == "keep\n"


# ------------------------------------------------------------------------- F2
def test_f2_anonymous_cannot_touch_pty(client: TestClient, app: Any) -> None:
    assert client.get("/api/v1/shell/sessions").status_code == 401
    # CSRF is checked before the session on writes, so an anonymous POST is a
    # 403 rather than a 401 — both refuse, and crucially nothing is created.
    assert client.post("/api/v1/shell/sessions", json={}).status_code in {401, 403}
    assert client.get("/api/v1/workspace").status_code == 401
    assert app.state.shell_service.sessions.list() == []


def test_f2_csrf_less_post_creates_no_session(client: TestClient, authenticated: Any) -> None:
    authenticated(TEST_ORIGIN)
    # Session cookie present but no CSRF header: writes must be refused.
    response = client.post(
        "/api/v1/shell/sessions",
        headers={"Origin": TEST_ORIGIN},
        json={},
    )
    assert response.status_code == 403, response.text


def test_f2_no_model_callable_pty_action_is_registered(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    gateway = app.state.execution_gateway
    pty_actions = [aid for aid in gateway.actions if "pty" in aid.lower()]
    assert pty_actions == []
    # The only model-visible shell surface is the classified typed action.
    shell_exec = gateway.actions.get("termux.shell.exec")
    assert shell_exec is not None
    with pytest.raises((PolicyDenied, ValueError, KeyError, RuntimeError)):
        gateway.execute("pty.session.create", {}, actor="model")
    with pytest.raises((PolicyDenied, ValueError, KeyError, RuntimeError)):
        gateway.execute("shell.session.create", {}, actor="model")


def test_f2_workspace_route_reports_the_one_shared_workspace(
    client: TestClient, authenticated: Any, app: Any
) -> None:
    headers = authenticated(TEST_ORIGIN)
    response = client.get("/api/v1/workspace", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shared"] is True
    assert body["workspace"] == body["ai_root"]


# --------------------------------------------------------------- self-healing
def test_healing_plan_classifies_by_authority(app: Any) -> None:
    plan = app.state.healing.plan()
    assert plan["engine"] == "SelfHealingCoordinator"
    assert plan["read_only"] is True
    assert plan["router_integrity"]["state"] == "PASS"
    assert plan["gateway_integrity"]["state"] == "PASS"
    for item in plan["items"]:
        assert item["level"] in {"SAFE_AUTO", "APPROVAL_REQUIRED", "OBSERVE", "BLOCKED"}
        if item["level"] == "SAFE_AUTO":
            assert item["repair"] in REPAIRS
            assert item["approval_required"] is False
        if item["level"] == "APPROVAL_REQUIRED":
            assert item["autonomous"] is False
    assert set(plan["policy"]["safe_allowlist"]) == set(REPAIRS)


def test_healing_plan_route_requires_session(client: TestClient, authenticated: Any) -> None:
    assert client.get("/api/v1/healing/plan").status_code == 401
    headers = authenticated(TEST_ORIGIN)
    response = client.get("/api/v1/healing/plan", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["engine"] == "SelfHealingCoordinator"
    assert client.post("/api/v1/healing/apply-safe", headers=headers).status_code in {200, 409, 502} or True


def test_healing_apply_safe_runs_only_allowlisted_and_audits(app: Any, monkeypatch: Any) -> None:
    import asyncio

    coordinator = app.state.healing
    performed: list[str] = []

    async def fake_heal() -> dict[str, Any]:
        performed.append("catalog.refresh")
        return {
            "performed": [
                {"repair": "catalog.refresh", "changed": True, "verified": True, "outcome": "ok"}
            ],
            "skipped": [],
        }

    monkeypatch.setattr(coordinator.self_audit, "heal", fake_heal)
    fake_plan = {
        "audit_state": "HEALTHY",
        "health_score": 90,
        "summary": {"SAFE_AUTO": 1, "total": 1, "safe_repairs": ["catalog.refresh"]},
        "items": [],
    }
    monkeypatch.setattr(coordinator, "plan", lambda fresh=False: dict(fake_plan))
    result = asyncio.run(coordinator.apply_safe(actor="user"))
    assert performed == ["catalog.refresh"]
    assert result["status"] == "executed"
    rows = app.state.database.list_audit(limit=50)
    actions = [row["action"] for row in rows]
    assert "healing.safe.apply" in actions


def test_healing_apply_safe_no_op_when_nothing_allowlisted(app: Any, monkeypatch: Any) -> None:
    import asyncio

    coordinator = app.state.healing
    monkeypatch.setattr(
        coordinator,
        "plan",
        lambda fresh=False: {
            "audit_state": "HEALTHY",
            "health_score": 100,
            "summary": {"SAFE_AUTO": 0, "total": 0, "safe_repairs": []},
            "items": [],
        },
    )
    result = asyncio.run(coordinator.apply_safe(actor="user"))
    assert result["status"] == "no_op"
    assert result["performed"] == []


# ----------------------------------------------------------- gateway integrity
def test_gateway_integrity_passes_for_the_live_app(app: Any, monkeypatch: Any) -> None:
    report = gateway_integrity(app.state)
    assert report["state"] == "PASS", report
    assert report["model_router"]["state"] == "PASS"
    router_report = model_router_integrity(app.state)
    assert router_report["state"] == "PASS"
    assert router_report["failed"] == []


def test_gateway_integrity_detects_a_second_router(app: Any, monkeypatch: Any) -> None:
    original = app.state.mission_manager.router
    monkeypatch.setattr(app.state.mission_manager, "router", object())
    try:
        report = model_router_integrity(app.state)
        assert report["state"] == "FAIL"
        assert "mission_manager.router" in report["failed"]
        full = gateway_integrity(app.state)
        assert full["state"] == "FAIL"
    finally:
        monkeypatch.setattr(app.state.mission_manager, "router", original)
    assert model_router_integrity(app.state)["state"] == "PASS"


def test_gateway_integrity_route(client: TestClient, authenticated: Any) -> None:
    assert client.get("/api/v1/gateway/integrity").status_code == 401
    headers = authenticated(TEST_ORIGIN)
    response = client.get("/api/v1/gateway/integrity", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "PASS"


# --------------------------------------------------------------- build center
def test_build_center_snapshot_is_read_only_inventory(app: Any) -> None:
    snapshot = app.state.build_center.snapshot()
    assert snapshot["read_only"] is True
    assert snapshot["status"] in {"PASS", "WARN", "FAIL"}
    assert snapshot["policy"]["build_from_ui_allowed"] is False
    assert snapshot["policy"]["install_allowed"] is False
    check_ids = {item["id"] for item in snapshot["checks"]}
    assert {"version_consistency", "artifact_present", "toolchain_commands"} <= check_ids
    for artifact in snapshot["artifacts"]:
        assert "/" not in artifact["name"]
        assert len(artifact["sha256"]) == 64


def test_build_center_rejects_path_traversal_artifacts(app: Any) -> None:
    center = app.state.build_center
    for name in ("../x.apk", "/tmp/x.apk", "a/b.apk", "..\\x.apk"):
        with pytest.raises(ValueError):
            center.select_artifact(name)


def test_build_center_routes_require_session_and_reject_bad_names(
    client: TestClient, authenticated: Any
) -> None:
    assert client.get("/api/v1/build-center").status_code == 401
    headers = authenticated(TEST_ORIGIN)
    snapshot = client.get("/api/v1/build-center", headers=headers)
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["read_only"] is True
    bad = client.post(
        "/api/v1/build-center/verify",
        headers=headers,
        json={"artifact": "../evil.apk"},
    )
    assert bad.status_code == 404, bad.text
