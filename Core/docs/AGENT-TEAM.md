# AGENT TEAM — COORDINATED 10-ROLE ENGINEERING LAYER

Date: 2026-12-16
Source: `Core/xgpt_os/core/agent_team.py`, wired in `Core/xgpt_os/app.py`,
routes in `Core/xgpt_os/api/routes/system.py`, tests in
`Core/tests/test_agent_team.py`.

## 1. What was missing in Phase 0

The repository had a single `UnifiedOrchestrator` (intent → capabilities →
policy risk facade), a `MissionManager` execution pipeline and an
`Autopilot`, but no shared multi-role coordination model: tasks had no
specialist owner, no dependency/file-conflict arbitration and no rule that
prevented an agent from declaring work complete without evidence.

## 2. Implemented model

`AgentTeam` is an in-process coordination blackboard for exactly ten roles.
It is not a second runtime, model router, execution gateway or database.

| Role id | Responsibility |
| --- | --- |
| `chief_orchestrator` | Owns assignment order, dependency/conflict resolution and the final report. |
| `architect` | Project DNA, module boundaries and architecture-map accuracy. |
| `core_engineer` | Core changes (intent, missions, memory, gateway facade) through typed actions. |
| `runtime_engineer` | Internal Python runtime, lifecycle controller, ports, workspace and shell intents. |
| `android_engineer` | APK, Application-scoped lifecycle, foreground service, permissions and device adapters. |
| `gateway_engineer` | Model routing, provider health, fallback, quotas and gateway normalization. |
| `frontend_engineer` | Single dashboard, real-data binding and Persian RTL accessibility. |
| `security_engineer` | Approval, policy, secrets, session/CSRF and execution boundaries. |
| `qa_engineer` | Unit/integration/regression verification; rejects unverified completion. |
| `repository_engineer` | Repository layout, dependencies, docs and controlled cleanup manifests. |

## 3. Coordination rules

- **One plan source**: `AgentTeam.coordinate(plan)` consumes the
  `OrchestrationPlan` produced by the existing `UnifiedOrchestrator`; no model
  or second planner is called.
- **Deterministic assignment**: step `kind` (`verify` → QA) and intent/keyword
  scoring pick the role; ASCII keywords match whole tokens so `port` does not
  fire inside `report`.
- **Dependency ordering**: plan steps become ordered tasks (`depends_on`).
  A blocked task cannot start before its dependency is `COMPLETED`.
- **File conflict arbitration**: every task may declare file claims
  (`files=[...]`). Two active tasks claiming the same file produce a recorded
  conflict; the later task stays `BLOCKED` until the owner task completes.
  A `BLOCKED` task does not itself hold a claim.
- **Verification gate**: a task can only become `COMPLETED` via
  `complete_task(task_id, evidence)` where evidence is a non-empty list with
  at least one item containing `verified: true` and a non-empty
  `detail`/`command`/`source`/`summary`/`output`. Unverified attempts move the
  task to `AWAITING_VERIFICATION`. Model prose is never evidence.
- **No execution**: the module imports no subprocess/OS execution primitives
  and never calls the gateway. Actual work still runs through
  `MissionManager` → `ExecutionGateway` → `PolicyEngine` → `ApprovalManager`.

## 4. Read-only API

- `GET /api/v1/agents/team` (session required): roles, tasks, state counts,
  file claims, conflicts and the verification policy.
- `GET /api/v1/agents/team/plan?text=...` (session required): builds an
  orchestrator plan and returns a preview coordination plan (`persisted: false`),
  executing nothing and leaving the live board untouched. Empty text → `400`.

## 5. Honest status

- Unit/route tests: `Core/tests/test_agent_team.py` (10-role registry,
  assignment, evidence gate, dependencies, conflicts, no-execution guard,
  session-protected routes). Included in the full backend run recorded in
  `XGPT-VERIFICATION-LOG.md`.
- Dashboard: the Engineering view now has a **تیم عامل** tab (deep link to
  `GET /api/v1/agents/team` and the read-only `GET /api/v1/agents/team/plan`
  preview). It shows the ten roles, live board/conflicts/file claims and lets
  the owner preview role assignment for a sentence without persisting or
  executing anything (`persisted=false`). Frontend tests cover the real payload
  and assert that no execution/apply button exists.
- Not yet wired: MissionManager does not automatically create/advance team
  tasks from live missions. Execution coordination remains with the existing
  MissionManager pipeline until that integration is implemented and tested;
  the dashboard/registry state says so explicitly.
