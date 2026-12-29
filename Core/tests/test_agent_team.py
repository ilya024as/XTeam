from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from xgpt_os.core.agent_team import (
    ROLE_IDS,
    ROLES,
    AgentTeam,
    evidence_is_valid,
    extract_files,
)

TEAM_SOURCE = (
    Path(__file__).resolve().parents[1] / "xgpt_os" / "core" / "agent_team.py"
)


def test_team_defines_exactly_ten_specialist_roles() -> None:
    assert len(ROLES) == 10
    assert len(set(ROLE_IDS)) == 10
    assert set(ROLE_IDS) == {
        "chief_orchestrator",
        "architect",
        "core_engineer",
        "runtime_engineer",
        "android_engineer",
        "gateway_engineer",
        "frontend_engineer",
        "security_engineer",
        "qa_engineer",
        "repository_engineer",
    }
    for role in ROLES:
        assert role.name and role.name_fa and role.responsibility


def test_role_assignment_is_deterministic_per_step_kind() -> None:
    assert AgentTeam.assign_role("device.inspect", {"title": "بررسی گوشی", "kind": "probe"}) == "android_engineer"
    assert AgentTeam.assign_role("project.audit", {"title": "اجرای مجموعه تست", "kind": "verify"}) == "qa_engineer"
    assert AgentTeam.assign_role("shell.execute", {"title": "اجرای فرمان shell", "kind": "action"}) == "runtime_engineer"
    assert AgentTeam.assign_role("memory.delete", {"title": "حذف حافظه", "kind": "action"}) == "security_engineer"
    assert AgentTeam.assign_role("general.chat", {"title": "پاسخ", "kind": "report"}) == "chief_orchestrator"


def test_evidence_must_be_verified_and_descriptive() -> None:
    assert evidence_is_valid([])[0] is False
    assert evidence_is_valid([{"verified": False, "detail": "agent said it worked"}])[0] is False
    assert evidence_is_valid([{"verified": True, "detail": "   "}])[0] is False
    assert evidence_is_valid([{"verified": True, "command": "pytest -q", "detail": "12 passed"}])[0] is True


def test_task_cannot_complete_without_core_evidence() -> None:
    team = AgentTeam(orchestrator=None)
    task = team.register_task("Fix intent parsing", "core_engineer")
    assert team.complete_task(task.id, [{"verified": True, "detail": "done"}])["ok"] is False
    assert team.start_task(task.id)["ok"] is True
    unverified = team.complete_task(task.id, [{"verified": False, "detail": "model claims ok"}])
    assert unverified["ok"] is False
    assert unverified["task"]["state"] == "AWAITING_VERIFICATION"
    verified = team.complete_task(
        task.id,
        [{"verified": True, "command": "pytest -q tests/test_intent.py", "detail": "40 passed"}],
    )
    assert verified["ok"] is True
    assert verified["task"]["state"] == "COMPLETED"
    assert verified["task"]["evidence"][0]["verified"] is True


def test_dependencies_and_file_conflicts_are_enforced() -> None:
    team = AgentTeam(orchestrator=None)
    first = team.register_task(
        "Edit orchestrator", "core_engineer", files=["Core/xgpt_os/core/orchestrator.py"]
    )
    conflicting = team.register_task(
        "Refactor orchestrator", "architect", files=["Core/xgpt_os/core/orchestrator.py"]
    )
    assert conflicting.state == "BLOCKED"
    snapshot = team.snapshot()
    assert snapshot["conflicts"]
    assert snapshot["conflicts"][0]["files"] == ["Core/xgpt_os/core/orchestrator.py"]
    # The conflicting task cannot start while the first task is active.
    assert team.start_task(conflicting.id)["ok"] is False
    assert team.start_task(first.id)["ok"] is True
    assert team.complete_task(first.id, [{"verified": True, "detail": "pytest ok"}])["ok"] is True
    # Once the owner finishes, the blocked task is released.
    assert team.start_task(conflicting.id)["ok"] is True

    dependent = team.register_task(
        "Verify change", "qa_engineer", depends_on=[conflicting.id]
    )
    assert dependent.state == "BLOCKED"
    assert team.start_task(dependent.id)["ok"] is False


def test_coordinate_maps_plan_steps_to_roles_and_never_executes() -> None:
    team = AgentTeam(orchestrator=None)
    from xgpt_os.core.orchestrator import OrchestrationPlan

    plan = OrchestrationPlan(
        intent_id="device.inspect",
        label="بررسی امن و زندهٔ گوشی",
        confidence=0.9,
        language="fa",
        steps=[
            {"id": "runtime", "title": "بررسی محیط اجرا", "kind": "probe", "capabilities": ["termux.runtime"]},
            {"id": "verify", "title": "اعتبارسنجی شواهد", "kind": "verify", "capabilities": []},
        ],
        capabilities=[],
        risk_level="LOW",
        requires_approval=False,
    )
    preview = team.coordinate(plan, persist=False)
    assert preview["persisted"] is False
    assert preview["task_count"] == 2
    assert preview["tasks"][0]["role"] == "android_engineer"
    assert preview["tasks"][1]["role"] == "qa_engineer"
    # Dependencies force ordered execution.
    assert preview["tasks"][1]["depends_on"] == [preview["tasks"][0]["id"]]
    assert team.snapshot()["task_count"] == 0


def test_extract_files_is_passive_text_parsing() -> None:
    found = extract_files("ویرایش Core/xgpt_os/app.py و android/README.md")
    assert "Core/xgpt_os/app.py" in found
    assert "android/README.md" in found


def test_coordination_layer_has_no_execution_primitives() -> None:
    source = TEAM_SOURCE.read_text(encoding="utf-8")
    for forbidden in (
        "subprocess",
        "os.system",
        "ProcessBuilder",
        "Popen",
        "gateway.execute",
        "execution_gateway",
    ):
        assert forbidden not in source


def test_agents_team_routes_are_session_protected(
    client: TestClient, authenticated: Any
) -> None:
    assert client.get("/api/v1/agents/team").status_code in {401, 403}
    assert client.get("/api/v1/agents/team/plan?text=وضعیت گوشی").status_code in {401, 403}

    headers = authenticated()
    snapshot = client.get("/api/v1/agents/team", headers=headers)
    assert snapshot.status_code == 200
    payload = snapshot.json()
    assert payload["role_count"] == 10
    assert payload["verification_policy"]["completed_requires_core_evidence"] is True

    plan = client.get("/api/v1/agents/team/plan", params={"text": "وضعیت گوشی را بررسی کن"}, headers=headers)
    assert plan.status_code == 200
    body = plan.json()
    assert body["task_count"] >= 1
    assert body["persisted"] is False
    assert all(task["role"] in ROLE_IDS for task in body["tasks"])
    # Planning does not leak tasks onto the live board.
    assert client.get("/api/v1/agents/team", headers=headers).json()["task_count"] == 0

    assert client.get("/api/v1/agents/team/plan?text=", headers=headers).status_code == 400
