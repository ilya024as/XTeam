# XGPT — Module Ownership Map (Phase Zero)

One owner per responsibility. "Owner" = the module that is authoritative for
that data/behavior; callers must go through it. Every row cites symbols read
from source. `[UNCERTAIN]` marks unresolved ownership.

Legend: **A** = authoritative, **R** = reads via owner, **?** = contested.

## 1. Data ownership

| Data / concern | Authoritative owner | Source | Other readers/writers (must go through owner) |
|---|---|---|---|
| SQLite DB, schema, migrations | `xgpt_os.database.Database` | `database.py:62 initialize` | all modules `Database.connect()`; `user_version=10` |
| Sessions / pairing / handoff | `xgpt_os.security.PairingService` | `security.py:229` | `routes.py` (auth routes) |
| Conversations / messages | `Database` (tables) + route handlers | `database.py:68,105` | `missions.py` `_conversation_history` |
| Missions / mission_events | `xgpt_os.core.missions.MissionManager` | `missions.py:416` | `routes.py` (mission routes) |
| Memories / versions | `xgpt_os.core.memory.MemoryManager` | `memory.py` (`MemoryManager`) | `knowledge.py`, `missions.py`, routes |
| Knowledge graph | `xgpt_os.core.knowledge.KnowledgeGraph` | `knowledge.py` (`ensure_built/build`) | derived only (I9) |
| Approvals | `xgpt_os.core.policy.ApprovalManager` | `policy.py:44` | `ExecutionGateway`, `missions.py` |
| Audit log | `Database.add_audit` via `ExecutionGateway` | `policy.py:307,341` | routes (read `/audit`) |
| Provider credentials (0600) | `xgpt_os.providers.credentials` | `credentials.py` (`load_into_environ`) | `routes.py /models/credentials` |
| Provider configs | `config.Settings` + `providers/user_providers.py` | `config.py:110 _load_providers` | `ModelRouter` |
| Model routes / catalog / usage | `xgpt_os.providers.router.ModelRouter` | `router.py:254` | `missions.py`, diagnostics |
| Capability probes / state | `xgpt_os.device.registry.CapabilityRegistry` | `registry.py` | `app.py`, diagnostics, orchestrator |
| Consent / grants | `xgpt_os.device.permissions.PermissionCenter` | `permissions.py` (`gate`) | `ExecutionGateway.permission_gate` |
| Terminal / PTY sessions | `device.pty_sessions.PtySessionManager`, `device.shell.ShellService` | `pty_sessions.py`, `shell.py` | routes (SSE `/shell/sessions/{id}/stream`) |
| Workspace files/git/tests | `xgpt_os.core.tools.WorkspaceTools` | `tools.py:460` | gateway actions `workspace.*` |
| Runtime process lifecycle | `xgpt_os.launcher` + `runtime.detect_service` | `launcher.py`, `runtime.py` | `routes.py /runtime` |
| Update engine | `xgpt_os.update_engine.UpdateEngine` | `update_engine.py` | `launcher.py Xgpt update` |
| Android capsule runtime | `android/RuntimeInstaller.java` | `RuntimeInstaller.java` | `MainActivity.java` |
| Android companion (2nd app) | `Core/android-companion` `ai.xgpt.companion` | `MainActivity.kt` | **foundation only — not connected to Core, no APK built** (resolved; see `ARCHITECTURE_AUDIT` §10.1) |
| Frontend API contract | `Core/frontend/src/api.ts` | `api.ts:1112` | all panels |
| OpenCode HUD plugins | `Core/opencode/plugins/*` | `lib.ts`/`tui.tsx` | separate surface |

## 2. Execution / mutation ownership

| Responsibility | Owner | Path | Notes |
|---|---|---|---|
| All mutations | `ExecutionGateway` | `policy.py:212 execute/execute_user/execute_user_async` | I1 single mutation path |
| Risk decision | `PolicyEngine.decide` | `policy.py:192` | model cannot run `model_callable=False` |
| Approval lifecycle | `ApprovalManager` | `policy.py:44` | single-use, hash-bound |
| Model/provider calls | `ModelRouter.run/_invoke` | `router.py:1801,2110` | streaming + cooldowns |
| Shell (model) | `device.shell.ShellService.classify_command` | `shell.py` | typed, workspace-confined |
| Device (Shizuku/Termux) | `device.shizuku.ShizukuRishAdapter`, `device.termux.TermuxAPIAdapter` | `shizuku.py`, `termux.py` | proposal-only mutations (I5) |

## 3. Contested / unresolved ownership (must be resolved before refactor)

1. **Shizuku / device capability** — owned by `android/` capsule *and*
   `Core/android-companion` (Kotlin `ShizukuCapabilityAdapter`).
   `[UNCERTAIN]` which is canonical.
2. **Event publishing** — six tables, no single owner/bus.
   `[UNCERTAIN]` intended canonical event surface.
3. **`launcher.py` (2,804 LOC)** — owns CLI + update + repair + runtime
   inventory + provider presets + Termux integration; overlaps `update_engine`,
   `runtime_render`, `runtime.py`. God-module risk.
4. **`api/routes.py` (1,945 LOC, 96 routes)** — de-facto owner of every HTTP
   concern; no service layer beneath it.

## 4. Safe-to-extend vs. guardrails

- **Guarded (do not weaken):** `core/policy.py` (I1-I5), `security.py`
  (I8/I11), `core/memory.py` (I6/I7), `core/knowledge.py` (I9).
- **Extendable:** `core/intent.py`, `core/missions.py` (observability),
  `providers/router.py`, `core/tools.py`, `frontend/src`.

*Prepared: 2026-12-08 · revision `b6429c15`.*
