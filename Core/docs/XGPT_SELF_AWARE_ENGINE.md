# XGPT Self-Aware Engine — capability truth, diagnostics and safe repair

**Proposal for existing XGPT Core; no code/data migration performed.**

## Purpose and boundary

Make existing capability registry, provider health, runtime truth, diagnostics, incidents and repair paths coherent behind a first-class **XGPT Self-Aware Engine**. This is not an LLM that guesses its own health and not a new agent core. It is a deterministic evidence collector, correlation/hypothesis engine and guarded repair planner. Language models may summarize or rank evidence, but cannot create verification facts or execute repair outside `ExecutionGateway`.

Existing foundation: `device/registry.py`, `device/evidence.py`, `device/permissions.py`, `providers/router.py`, `core/runtime_truth.py`, `runtime.py`, `core/diagnostics.py`, `core/dashboard_health.py`, `core/self_audit.py`, `core/self_engineering.py`, `core/healing.py`, `core/qa_gates.py`, `core/policy.py`, `core/gateway.py`, SQLite `capability_checks` / `model_probes` / `model_usage` / audit tables, and `/api/v1/capabilities`, `/diagnostics`, `/selfcheck`, `/dashboard/health`, `/healing/plan`. The task is unification and truthful lifecycle, not duplicating all existing code.

## Capability registry contract

Stable machine ID, Persian display name, owning component, declared dependency IDs, permission IDs, current state, checked timestamp, evidence references, recovery options, risk class, and validity/expiry. One record must not confuse static config with execution evidence.

```json
{
  "id": "provider.openrouter.chat",
  "name_fa": "پاسخ‌گویی OpenRouter",
  "owner": "providers.router",
  "dependencies": ["runtime.api", "provider.openrouter.auth", "network.egress"],
  "required_permissions": ["provider.prompt_egress.consent"],
  "state": "NOT_TESTED",
  "last_verified_at": null,
  "evidence_refs": [],
  "recovery_options": ["provider.credentials.check", "provider.inference.verify"],
  "risk": "external_data_egress"
}
```

Registry state vocabulary exactly: `CONFIGURED`, `AVAILABLE`, `VERIFIED`, `DEGRADED`, `FAILED`, `BLOCKED`, `UNKNOWN`, `NOT_TESTED`. Preserve distinctions:

- `CONFIGURED`: configuration/secret *presence* discovered; not accepted by provider.
- `AVAILABLE`: health/readiness endpoint or executable responds; not representative task result.
- `VERIFIED`: a bounded representative operation succeeded at `last_verified_at`, bound to exact model/adapter/runtime identity and still fresh.
- `DEGRADED`: partial operation, stale verification, reduced capability or degraded dependency.
- `FAILED`: a recent explicit check failed; preserve error type/status and time.
- `BLOCKED`: known permission, owner consent, provider policy, network region, missing dependency, or unsupported platform condition prevents execution. Include blocker source, do not label failure as code bug.
- `UNKNOWN`: contradictory, unreadable, stale or insufficient evidence prevents honest classification.
- `NOT_TESTED`: no probe was requested/run since this version. This is not unknown and not a failure.

### Proposed first registry domains

| IDs/pattern | Discovery evidence | Must not claim |
|---|---|---|
| `runtime.api`, `runtime.identity`, `runtime.database` | `/health`, process/PID command confirmation, DB health and runtime version/data root | port open alone means app healthy |
| `ui.api_connectivity`, `ui.bundle_freshness` | UI request health + served bundle/source build stamp | page loaded means all APIs work |
| `tool.<id>` | actual action registration/schema + gateway policy + non-mutating check or approved test | tool implementation file exists means callable |
| `provider.<id>.configured`, `.auth`, `.model.<id>.inference`, `.stream`, `.tools` | config presence; provider auth check; real test response; capability probes separately | models/catalog endpoint means answering |
| `permission.<scope>` | OS/PermissionCenter/user consent evidence with checked time | XGPT consent equals Android OS grant |
| `workspace.read`, `.write`, `.shell` | effective canonical workspace path resolution/read-only probe/write only in disposable fixture; shell probe | path string in settings means accessible |
| `process.<service>` | supervisor + command line identity + readiness + ownership | PID file/port alone identifies runtime |
| `dependency.<name>` | package resolution/version/health and compatible ABI | python import or package metadata means operational |
| `tests.<suite>` | last dated test result for exact revision + command + exit code + collection count | any historical green means current checkout green |
| `recovery.<action>` | registered recovery action preconditions and rollback capability | availability of a “Repair” button means repair safe |

Probe costs and data-egress scope are metadata. External inference requires consent and clear prompt-egress notice. A read-only directory probe should not write a test file in owner data.

## Evidence record

Persist append-only evidence (or immutable row with digest) containing: `evidence_id`, `capability_id`, `source_component`, `observed_at`, `expires_at`/freshness window, `revision`/runtime identity, `probe_kind`, safe outcome, normalized error kind, status code, latency, evidence URI/ref, redacted digest/summary and `side_effect_class`. Do not store raw provider headers/keys, prompts, whole process environment, arbitrary file content, user clipboard or sensitive shell output. Evidence must be reproducible without leaking its underlying secret.

Current `capability_checks` holds state, permission/consent, checked timestamps, failure reason, probe/transport, evidence JSON; `model_probes` holds route capability pass/detail/time. Extend compatibly after backup/migration test rather than introducing a second incompatible registry. Retention/size bounds required.

## Self-diagnostic lifecycle

```text
Trigger (user / health tick / incident)
  → discover installed/configured/owned components
  → run bounded health and policy-safe capability probes
  → compare with expected dependency graph and last-known baseline
  → create incident when actionable regression is detected
  → collect redacted logs/IDs/status/trace/evidence refs
  → correlate time, component, dependency, request/trace IDs and blast radius
  → produce ranked hypotheses (never confirmed by inference alone)
  → optionally reproduce in isolated fixture or safe read-only probe
  → state confidence only when calibrated to explicit evidence rules
  → create repair plan with preconditions, risk/permission, snapshot/rollback
  → approval (if class requires) → gateway execution → append-only result
  → target regression tests → re-probe same capability/runtime revision
  → close as VERIFIED / PARTIAL / FAILED / ROLLED_BACK and report
```

Progress is event-based: `stage`, `started_at`, `finished_at`, `evidence_ref`, status. Do not estimate percentage or announce “repairing” while waiting for user approval. Health tick is a snapshot, not a test suite; current background self-audit auto-applies only its explicit safe allowlist. New engine must preserve this and not silently widen it.

### Hypothesis and confidence rules

`confirmed_root_cause` is null until reproduced by a direct test or strong causal evidence plus successful post-fix verification. Store each hypothesis separately with `explanation`, supporting/refuting evidence IDs, `confidence_basis` and status `OPEN | SUPPORTED | REFUTED | CONFIRMED`. Confidence value must be derived from a defined calibration/rule set and explain evidence, not generated as plausible-looking AI decimal. For insufficient data use `UNKNOWN` rather than low-but-precise percentage.

Example: HTTP 403 from a gateway is a confirmed observed response; its cause might be authentication, geo-policy or upstream ACL. Only classify `policy_blocked` if response content/provider-specific error evidence supports it; otherwise `403_unclassified`. Do not infer “bad key” from 403 alone.

## Incident schema

```json
{
  "incident_id": "uuid",
  "occurred_at": "RFC3339 UTC",
  "updated_at": "RFC3339 UTC",
  "component": "providers.openrouter",
  "severity": "info|low|medium|high|critical",
  "user_symptom": "پاسخ از مدل دریافت نشد",
  "technical_error_code": "policy_blocked|auth|rate_limited|...",
  "request_id": "opaque id or null",
  "trace_id": "W3C trace id or null",
  "evidence_refs": ["evidence-id"],
  "hypotheses": [{"id":"h1","status":"OPEN","basis_refs":["evidence-id"]}],
  "confirmed_root_cause": null,
  "confidence": {"value": null, "basis": "not enough independent evidence"},
  "user_impact": "Model response unavailable; other routes may work",
  "proposed_repair": {"plan_id":"...","summary_fa":"..."},
  "required_permission": "provider.prompt_egress.consent|none",
  "verification_status": "NOT_TESTED|PENDING|PASSED|FAILED|PARTIAL|ROLLED_BACK",
  "created_revision": "sha",
  "redaction_profile": "support-safe-v1"
}
```

Store evidence/hypotheses separately enough that reports can show what was measured vs inferred. Keep prompt content and secret values outside incident by default. Request IDs can be returned to client; trace IDs may be shared with optional OpenTelemetry context later.

## Repair classes and safeguards

| Class | Policy | Examples |
|---|---|---|
| **1 — safe automatic** | Read-only, bounded, idempotent, no external data mutation; can run in health check. | check port/listener identity; health GET; check API connectivity; provider status/auth endpoint if non-costly; parse configs without revealing values; test-owned temp workspace; run offline regression test on a disposable copy. |
| **2 — explicit approval** | State-changing, quota/billing/data egress, user data or restart impact; show exact change, backup, permission and rollback. | config correction; install package; service restart; migration; adding provider; sharing prompt to external provider; workspace write; update app. |
| **3 — dangerous/blocked by default** | Irreversible or privilege/credential/security-sensitive; remains unavailable unless a separate explicit authorization workflow exists. | data deletion/reset; replacing/revoking secret; signing key changes; unrestricted shell/root/Shizuku; disabling trust/permission gates; changing network bind/CORS; downgrade/uninstall; forced update. |

Every plan needs `plan_id`, target revision/object, exact proposed diff/argv, risk, dependency/precondition checks, required grant, timeout, rate budget, owner, idempotency key, creation/expiry time and user approval reference. Before execution: snapshot in owner-private area with digest and free-space check; acquire lock; re-read target and abort on changed precondition; validate path; execute via existing gateway. After: capture bounded sanitized output, run targeted regression tests and capability probe, write immutable execution record. Rollback must verify prior hash/state, execute only if safe, and record rollback result even if it fails.

- Snapshot does not make a destructive action safe; restore should be tested.
- A SQLite migration runs only after an owner-approved backup and proven migration test on a copy. Never reset the live DB.
- Secret replacement is user-only: XGPT may say a credential is rejected and open the proper key entry UI, never invent, fetch, echo, or overwrite a secret.
- Runtime restart risk depends on owner process, service supervisor and pending mission/terminal state. Never kill unknown process IDs or restart a proxy on diagnostic assumption alone.

## API/UI integration proposal

Use existing API groups where possible; propose names only when implementation begins:

- `GET /api/v1/capabilities` remains current projection; add stable full evidence schema rather than parallel status endpoint.
- `GET /api/v1/incidents`, `GET /api/v1/incidents/{id}`, `POST /api/v1/diagnostics/run` (request selects safe checks; provider prompt test requires explicit consent), `GET /api/v1/repair-plans/{id}`, `POST /api/v1/repair-plans/{id}/approve`, `/execute`, `/rollback` via ExecutionGateway.
- Every mutation has owner session + CSRF, exact typed DTO, idempotency and audit. Do not publish externally reachable unauthenticated diagnostics.
- UI primary user card: Persian symptom + impact + one safe next step. Expand to evidence timeline, hypotheses, and technician details; no raw secrets/stack traces/absolute private path in routine view.

## Acceptance criteria

1. Empty config is `NOT_TESTED`/`UNKNOWN`, never green.
2. Every `VERIFIED` capability has one fresh evidence ref linked to exact revision/model/runtime and operation result.
3. Failed/stale probe transitions are deterministic; dependency health propagates to dependent capability with cause refs.
4. Incidents distinguish confirmed cause from hypotheses and render only reproducible confidence basis.
5. No Class 2 action runs without the matching explicit approval bound to exact plan hash; all Class 3 actions reject by default.
6. Automatic checks are bounded, read-only and do not exceed provider quota or send prompt text without consent.
7. Repair execution includes snapshot/precondition/audit/post-test/rollback status; failures produce incidents, not fake success.
8. Core remains useful if capability adapters or providers are absent; statuses show `BLOCKED`/`NOT_TESTED` accurately.
9. Tests cover state mapping, stale evidence, correlation, redaction, approval replay, changed precondition, migration snapshot and rollback failure.
