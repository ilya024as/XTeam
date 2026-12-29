# XGPT Mission 22 — Self-Healing Architecture

**Date:** 2026-12-15 · **Module:** `Core/xgpt_os/core/healing.py` (`SelfHealingCoordinator`),
wired in `Core/xgpt_os/app.py` as `app.state.healing`; routes in
`Core/xgpt_os/api/routes/system.py`.

## Principle

Self-healing is **evidence-bound and authority-graded**. The coordinator
never invents a repair, never edits code/configuration, never touches the
device, and never executes anything outside the pre-existing diagnostics
allowlist (`diagnostics.REPAIRS`). It consumes evidence that already exists:

- `SelfAudit.report()` — diagnoses with severity, cause, remediation, evidence.
- `DashboardHealthAgent.check()` — per-section PASS/WARN/FAIL/UNKNOWN with sources.
- `SystemDiagnostics.REPAIRS` — the allowlist (single source of truth).
- `gateway_integrity` / `model_router_integrity` — single-gateway invariant.

## Authority levels

| Level | Meaning | Autonomous? | Approval? |
|---|---|---|---|
| `SAFE_AUTO` | Finding maps to a `REPAIRS` repair id | Yes, via apply-safe only | No per-operation approval (pre-approved allowlist) |
| `APPROVAL_REQUIRED` | Real change outside the allowlist, or gateway/router integrity failure | **Never** | Owner decision required; coordinator only names the next step |
| `OBSERVE` | Informational / historical finding | No action offered | — |
| `BLOCKED` | Probe unavailable (UNKNOWN section / probe exception) | No | Recorded as blocker, never fake PASS |

Duplicate findings from self-audit and dashboard-health describing the same
repair are merged (both sources preserved in evidence) so the owner sees one
short plan.

## Execution path (`apply_safe`)

1. Build plan; collect `SAFE_AUTO` repairs (∩ `REPAIRS`).
2. If none → `status: no_op` with reason; nothing runs, no audit row claiming work.
3. Else run the existing `SelfAudit.heal()` (which itself only runs allowlisted
   repairs), then re-plan with fresh evidence.
4. `changed`/`verified` are computed from before/after state (audit state,
   health score, per-repair outcomes) — a repair that ran without improving
   anything is reported `verified=false`, never silently counted as fixed.
5. One audit row `healing.safe.apply` (actor `user`) records safe repairs,
   performed outcomes, before/after. Concurrent applies are serialised by an
   `asyncio.Lock`.

Routes (all session+CSRF via `require_session`):
`GET /api/v1/healing/plan` (read-only), `POST /api/v1/healing/apply-safe`,
`GET /api/v1/gateway/integrity`.
Dashboard: System panel «خودترمیمی» tab (summary counts, per-item level/cause/
next-step/evidence, apply-safe button disabled when no safe repairs) and the
existing «تاریخچهٔ اصلاح» tab now also surfaces `healing.safe.apply` rows.

## Gateway / ModelRouter integrity

`Core/xgpt_os/core/gateway_integrity.py` inspects live references only:
`unified_gateway.models`, `mission_manager.router`, `diagnostics.router`,
`autopilot.router ∈ {None, router}`,
`self_engineering.graph_builder.model_router`, plus facade identity checks
(`unified.execution is execution_gateway`, `execution.policy is policy_engine`,
`unified.missions is mission_manager`). The gateway verdict fails when the
router verdict fails. A failure appears in the healing plan as a critical
`APPROVAL_REQUIRED` invariant item — wiring fixes stay a human decision.

## Failure behaviour

- Probe exceptions degrade to `UNKNOWN`/`BLOCKED` items with the exception
  type as evidence; planning never raises to the dashboard.
- Unknown/forbidden repair ids are rejected by the underlying diagnostics
  layer (`ValueError`) and surfaced, not swallowed.
- `apply-safe` on a healthy system is an honest no-op.

## Tests

`Core/tests/test_mission22_fixes.py`: plan classification invariants (SAFE_AUTO
repairs ⊆ `REPAIRS`, APPROVAL_REQUIRED never autonomous), route auth,
apply-safe runs only the allowlisted repair and writes the audit row,
no-op path, gateway PASS on the live app and FAIL detection after swapping
`mission_manager.router` for a second object. Frontend:
`SystemPanel.test.tsx` Mission 22 describes (healing tab renders authority
levels; no unsafe auto action claimed).
