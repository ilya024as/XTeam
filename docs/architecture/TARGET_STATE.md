# Target State (Mission 1)

This is the architecture the remaining missions build toward. It extends the existing backend (`Core/xgpt_os/`) and does not add a second brain, router, or gateway. Where a component already exists, the target names it and says what changes. Items marked **DECISION** need a user answer before implementation.

## 1. Principles

1. **One Core.** `Core/xgpt_os/` remains the only control plane. OpenCode and FreeToken are adapters beneath it.
2. **One router.** `providers/router.py` (`ModelRouter`) owns model selection. FreeToken becomes one provider adapter inside it.
3. **One execution gateway.** `core/policy.py` (`ExecutionGateway`, `PolicyEngine`, `ApprovalManager`) is the only path that runs an action. Every adapter (OpenCode, Shizuku, Termux, MCP, file writes) is registered as typed `ActionSpec`s and reached through it (invariants I1, I2, I4, I5).
4. **Truthful status.** A process existing is not a service being ready. Readiness is decided by health probes and capability probes, never by a PID alone (invariant I10).
5. **Least privilege.** Each agent role, MCP server, and adapter declares the scopes it may use. Denial is the default.
6. **Loopback only.** Every service binds to `127.0.0.1`. Secrets are read from files with mode `0600`, never placed in logs, reports, or Git.

## 2. Layered view

```
 Persian user input (chat, terminal, Android, dashboard)
        │
 ┌──────▼──────────────────────────────────────────────────────────┐
 │ XGPT Core (Core/xgpt_os, API 127.0.0.1:41813, session + CSRF)    │
 │                                                                  │
 │  Intent engine ──► Planner ──► Task state (orchestrator)         │
 │  (core/intent.py)   (new)       (core/orchestrator.py,           │
 │                                  core/missions.py)               │
 │        │                                                         │
 │        ▼                                                         │
 │  Model router ◄── policy (routing rules, budgets, fallback)      │
 │  (providers/router.py)                                           │
 │        │                                                         │
 │        ▼                                                         │
 │  Execution gateway (core/policy.py)  ◄── approvals (exact, 1-use)│
 │        │                                                         │
 │        ├──► Tool registry: OpenCode engine · Shizuku · Termux    │
 │        │      · file/shell (typed) · MCP servers (registered)    │
 │        │                                                         │
 │        ▼                                                         │
 │  Verification engine (core/qa_gates.py, probes, evidence)        │
 │        │                                                         │
 │        ▼                                                         │
 │  Recovery controller (core/healing.py + bounded loop)            │
 └──────────────────────────────────────────────────────────────────┘
        │                    │                      │
  OpenCode engine       FreeToken gateway       Android adapters
  (execution only)      127.0.0.1:<port>        (app, Shizuku, Termux)
  opencode/engine/      opencode/freetoken/     android/
```

## 3. Mapping the mission's folder tree onto the repository

The mission's target tree is an **installed workspace** under `~/work/XGPT/`. The repository is the source of truth. No folder is created that duplicates an existing one.

| Mission folder | Repository location | Action |
|---|---|---|
| `app/android/` | `android/` (product app) | consolidate with `Core/android-companion/` (**DECISION D1**) |
| `app/dashboard/` | `Core/frontend/` | keep; add Persian terminal and agent panels |
| `app/api/` | `Core/xgpt_os/api/` | keep |
| `app/chat/`, `app/workspace/`, `app/terminal/` | `Core/frontend/src/*Panel.tsx`, `device/pty_sessions.py` | keep; extend |
| `core/orchestrator/`, `core/intent/`, `core/planner/`, `core/memory/`, `core/policy/`, `core/verification/`, `core/recovery/` | `Core/xgpt_os/core/` | keep modules; add `planner.py` and a recovery controller module |
| `opencode/engine/` | installed under `~/work/XGPT/opencode/engine/` (gitignored) | new install target |
| `opencode/config/` | `opencode/config/` in repo: templates only, no secrets | new (templates) |
| `opencode/agents/`, `commands/`, `skills/`, `plugins/` | `Core/opencode/plugins/` (existing), `.opencode/commands/` (developer only) | keep; do not mix developer and product commands |
| `opencode/freetoken/` | installed under `~/work/XGPT/opencode/freetoken/` (gitignored, pinned commit) | new install target |
| `providers/router/`, `adapters/`, `catalog/` | `Core/xgpt_os/providers/` | keep; add FreeToken adapter |
| `android/shizuku/`, `adb/`, `accessibility/`, `termux-api/` | `Core/xgpt_os/device/` (server side) and `android/` (app side) | keep; reorganise only after tests |
| `runtime/manager/`, `services/`, `health/`, `state/`, `logs/` | `Core/xgpt_os/runtime.py`, `core/runtime_supervisor.py`, `launcher.py` | consolidate behind one manager (later) |
| `scripts/bootstrap|install|upgrade|repair|backup|diagnostics|verify/` | repo root `scripts/` (new) | **new** (preflight added now) |
| `tests/unit|integration|device|acceptance/` | `Core/tests/` (backend), `tests/unit/` (root scripts), `tests/device/` and `tests/acceptance/` (new, device-side) | add per milestone |
| `docs/` | `docs/` (root, new docs) and `Core/docs/` (existing) | single current doc per topic |
| `backups/` | `~/work/XGPT/backups/` (install-time, never in Git) | new |

The existing project `~/work/xgpt-integration` is **preserved and never written to** by any installer. It is only read for detection (`preflight.sh` reports its presence).

**DECISION D2:** Is `~/work/XGPT/` the Git checkout of this repository itself (recommended, one source), or a separate install prefix with the checkout in `~/work/XGPT/src/`? The recommendation is the checkout itself, with FreeToken and the OpenCode engine nested under ignored paths.

## 4. Typed interfaces

Existing types are extended, not replaced. Core already has `ActionSpec` (`policy.py:242`), `IntentResult`/`IntentContext` (`intent.py:1268–1298`), `GatewayRequest`/`GatewayResult`/`ModelRoute` (`router.py:139–230`), `OrchestrationPlan`/`CapabilityDescriptor` (`orchestrator.py:58–100`), `CapabilityEvidence` in `agent_team.py`.

New types to add (one module each, Python `dataclass(frozen=True)`, serialisable to JSON):

| Type | Module | Purpose |
|---|---|---|
| `Task` | `core/orchestrator/tasks.py` (new) | id, correlation_id, owner, state, parent, created/updated |
| `Intent` | `core/intent.py` (extend) | id, label, confidence, polarity (`do` / `ask` / `forbid`), target, constraints, risk |
| `Plan` / `PlanStep` | `core/planner/` (new) | ordered steps, dependencies, required scopes, approval needs, expected result |
| `Agent` | `core/agent_team.py` (extend) | role id, allowed actions, allowed paths, prompt id |
| `Provider` / `Model` | `providers/base.py` (extend) | id, kind (`free`/`paid`/`local`), capabilities: tool_calls, streaming, context_window, latency |
| `Tool` | `core/tools.py` (extend) | name, schema, scope, timeout, side-effect class |
| `Permission` | `core/policy.py` (extend) | scope id, grant state, granted_by, expires_at |
| `Execution` | `core/policy.py` (extend) | action id, actor, correlation_id, decision, result hash (no raw params) |
| `Verification` | `core/qa_gates.py` (extend) | check id, command, exit code, evidence path, verdict |
| `RecoveryEvent` | `core/healing.py` (extend) | trigger, classification, action, backup id, outcome |

Every execution carries a **correlation id** (`core/correlation.py` and `api/correlation.py` already exist; the target is that the id is set once at intake and copied into every `Execution`, `RecoveryEvent`, and audit row).

## 5. Persian-native intelligence

Target pipeline for each user message:

1. **Normalise:** Persian/Arabic `ي ك` to `ی ک`, ZWNJ handling, digit folding, tatweel removal (`intent.py:216` already normalises; extend tests).
2. **Polarity pass (new):** detect prohibitions and negations before intent scoring: «دست نزن» (do not touch), «بدون …» (without …), «نه»/«نکن» (no/don't), «ممنوع» (forbidden). A forbidden or negated destructive phrase must never resolve to a mutating intent. This addresses F-INTENT-2 and F-INTENT-3.
3. **Intent:** keyword/fuzzy scoring (existing), plus new intents for provider/model switch (F-INTENT-4) and terminal open.
4. **Constraint extraction:** target paths, "keep" constraints (for example «بدون پاک کردن پروژه»), risk class.
5. **Plan:** the planner emits steps with scopes and approval needs. Destructive or sensitive steps require approval (I3, I4).
6. **Context:** `IntentContext` (`last_intent`, `active_intent`, `pending_approval`) supports «مرحله قبلی رو ادامه بده» (already works with context).

Persian UI strings stay in Persian. Code, identifiers, and docs stay English (`AGENTS.md` §7).

## 6. Model routing policy

- **Providers:** the existing free providers (Kilo, OpenRouter, Unorouter via `providers/templates.py`), the FreeToken gateway (new), and user-configured providers. Each is a `Provider`; none is treated as free without a current evidence record (`cost_class` plus `cost_evidence_url`, `config.py:41`).
- **Virtual models:** `auto-smart` and `auto-fast` are XGPT routing policies. FreeToken receives them as model ids when it is the chosen provider. XGPT picks the provider and model; it does not blindly forward `auto-*`.
- **Capability gate:** a route is marked usable for a task only after a **real tool-call probe** succeeds, not after HTTP 200 (invariant from the mission). Probe results are cached with a timestamp and expire.
- **Reliability:** bounded retries (`max_attempts` in policy), per-route circuit breaker (open after N consecutive failures, half-open after cool-down), existing cooldowns (`cooldowns.py`), timeout per request, and a hard cap on fallback hops (no loops).
- **Session affinity:** a conversation keeps its route unless it fails or a clearly better one frees up (the same rule FreeToken documents).
- **Audit:** every switch writes a `RouteSwitch` audit row: from, to, reason, correlation id. Responses carry actual model attribution.

**DECISION D3:** Should OpenCode send its model calls **directly** to FreeToken (simple, what the mission's OpenCode step describes), or **through** the XGPT router (full policy, but adds a hop and a proxy)? Direct calls mean XGPT cannot see OpenCode's per-call routing; the proxy keeps it in control. Recommendation: direct for the first milestone, with XGPT reading FreeToken's usage data; revisit with evidence.

## 7. FreeToken integration

- Installed from upstream at a **pinned commit** (`a35bcf917b95aa95315f473a71fe48ec1d4d9fb8` at audit time), MIT attribution kept in `opencode/freetoken/LICENSE` (upstream file, unchanged).
- Installed by XGPT's own steps: `git clone` or archive download of the pinned commit, verify the commit SHA, `npm ci` against upstream's `package-lock.json`. No `curl | bash`.
- Runtime: `next start` (production build), bound to `127.0.0.1`, own data dir `~/work/XGPT/runtime/state/freetoken/` (PGlite; single-process rule respected), secrets in `.env.local` written once with `0600` and never overwritten if present.
- The **dashboard** is an optional view; the **API** is the required service; the **CLI** is optional; the **V-Run desktop app is excluded** (Electron, not needed on headless ARM64 and not a dependency of XGPT).
- Config-path override: upstream hardcodes `~/.freetoken/config.json` (`bin/freetoken.mjs:20`). XGPT carries a small, documented patch that reads an override variable, with a unit test, applied and checked with `git apply --check`. The override is optional; default behaviour is unchanged.
- Health: XGPT probes FreeToken's own endpoints (the upstream API surface, verified in Mission 4) and model listing; a model is "ready" only after a real generation and a real tool call succeed.

## 8. OpenCode engine

- Installed under `~/work/XGPT/opencode/engine/` from a **pinned version with a verified checksum**. The exact package source and version are determined in Mission 3 (see roadmap); the candidate sources are the npm registry (`registry.npmjs.org` is in the sandbox allowlist) and Termux packages on device.
- Configuration is **project-scoped**: XGPT writes `opencode.json` in the XGPT workspace (`~/work/XGPT/.opencode/opencode.json`, or `opencode.json` at the workspace root). OpenCode documents this location and its precedence (global `~/.config/opencode/opencode.json` < project `opencode.json` < `.opencode/opencode.json` < managed `/etc/opencode`).
- Secrets are referenced with OpenCode's documented `{file:...}` substitution (for example `{file:~/work/XGPT/runtime/secrets/freetoken.token}`), never written inline. `{env:...}` is also documented but env vars carry the secret into process lists, so the file form is preferred.
- Global `~/.config/opencode` and existing authentication are **never written** (fixes F-OC-2).
- The `xgpt` command enters the XGPT experience. `xgpt engine` (or `xgpt opencode`) is the explicit developer path to the raw engine.

## 9. Runtime

- One service manager in XGPT: start, stop, restart, status, health, logs, pid, port, version, provider status, model readiness, recovery state.
- Services: XGPT Core API (41813), FreeToken API (an auto-selected loopback port, recorded in state), OpenCode engine (on demand, not a daemon unless needed).
- **Single instance:** a lock file in `~/work/XGPT/runtime/state/` plus a PID check that verifies the command line (the existing `runtime.py:is_xgpt_process` does this for XGPT).
- **Readiness:** a service is `ready` only when its health probe passes, not when its PID exists.
- **Android background limits:** Android 12+ freezes or kills background processes of cached apps. The honest design is that a foreground service (type declared, notification shown) is needed to keep the runtime alive while the app is in use, and that after a reboot or force-stop nothing runs until the user opens XGPT or re-enables an explicit opt-in (the existing `android/` capsule already documents this model). No claim is made that a Debian process survives Android killing its host.
- Logs go to `~/work/XGPT/runtime/logs/` with redaction. Reports go to `~/work/XGPT/runtime/reports/` as JSON.

## 10. Android integration

- **Shizuku:** the app uses Shizuku's official API for permission state and binder connection state. Server-side `ShizukuRishAdapter` is read-only unless an action passes the gateway. States reported: not installed, installed but not running, binder not connected, permission not granted, granted, API incompatible.
- **Authorization:** the user grants permission through Shizuku's own dialog. XGPT never simulates a grant.
- **ADB:** diagnostics only (device list, `adb` availability, `adb shell getprop` read-only probes through the gateway). No automatic pairing or privileged install.
- **Termux:API:** fixed, allowlisted commands only (`device/termux.py` already does this).
- **Accessibility:** optional, no window content read and no gestures unless explicitly enabled and approved per action (current `XgptAccessibilityService` is a restricted no-op).
- **Device-side tests** run on the POCO and are listed as BLOCKED in Arena (see `docs/audit/TEST_EVIDENCE.md`).

## 11. MCP

- Registry module `Core/xgpt_os/mcp/registry.py` (new) with explicit registration only; configuration in `~/work/XGPT/runtime/state/mcp.json` (never committed). Each server record: id, command or URL, transport, declared tools with JSON schemas, scopes, enabled flag, timeout, health state.
- Default: **disabled**. No remote MCP server gets local file or shell access. A local MCP server runs with the minimum scopes and its tool calls pass through `ExecutionGateway`.
- Discovery (listing tools) and invocation are separate operations, tested separately. Every invocation is logged with a correlation id and redacted arguments.

## 12. Agents

Target: twelve roles with **distinct** tool scopes and prompts. Existing ten roles (`core/agent_team.py:63–148`) are kept, and six are added:

| Mission role | Existing role | Action |
|---|---|---|
| XGPT Orchestrator | `chief_orchestrator` | keep |
| Persian Intent Agent | — | add (wraps intent engine) |
| Planner Agent | — | add (wraps planner) |
| Software Engineer | `core_engineer` | keep, rename in docs only |
| Android Engineer | `android_engineer` | keep |
| Debian/Linux Engineer | `runtime_engineer` | keep, widen scope to Debian runtime |
| Terminal Engineer | — | add |
| Provider Engineer | `gateway_engineer` | keep, scope to providers |
| MCP Engineer | — | add |
| Security Auditor | `security_engineer` | keep |
| Test Engineer | `qa_engineer` | keep |
| Recovery Agent | — | add |

`architect` and `frontend_engineer` and `repository_engineer` remain as extras. Each role gets a scope list (paths and action ids) enforced by the gateway, not by its prompt.

**Parallel work:** file ownership is claimed per task (`agent_team.py` already detects overlapping file claims). Two agents may not write the same file; reviewers run before merge; tests re-run after integration.

## 13. Recovery

Loop: OBSERVE → DETECT → CLASSIFY → REPRODUCE → ROOT CAUSE → PLAN → BACKUP → PATCH → TEST → VERIFY → COMMIT or ROLLBACK.

- Observation sources already exist: `core/self_audit.py`, `core/qa_gates.py`, `core/dashboard_health.py`, `core/diagnostics.py`, `providers/health.py`, `runtime.py`.
- Bounded: at most N attempts per incident (default 2), each with a backup (`scripts/backup/backup-xgpt.sh`), each reversible.
- Scope: only approved paths; anything outside the approved list or touching secrets, data, or device permissions requires approval.
- Output: a repair history (`~/work/XGPT/runtime/reports/repair-history.jsonl`) and a recovery report per incident. Repairs that could not be reproduced or verified are reported as unresolved, never as fixed.

## 14. Security summary

- Loopback binding for every service; the runtime management API requires the session cookie and CSRF on writes (existing).
- Secrets: `0600` files under `~/work/XGPT/runtime/secrets/`, never in logs, reports, or Git; `.gitignore` already covers `.env*` and databases.
- Redaction for logs and audit rows (existing `policy._audit_params`, `_redact_text`).
- Dependency and supply-chain: pinned commits and lockfiles; SHA-256 checks for every downloaded engine or archive; `npm audit` and `pip-audit` are scheduled as verification steps, not assumed clean.
- No unofficial provider (`deepseek_web.py`) is on the default route (F-SEC-2).
