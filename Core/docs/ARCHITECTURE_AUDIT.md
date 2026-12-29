# XGPT — Architecture Audit (Phase Zero)

Evidence-based audit of the **live repository**. Every finding cites file paths
and symbols read from source. Conclusions that could not be confirmed from
source are marked `[UNCERTAIN]`. Filenames alone are never treated as evidence.

## 0. Repository identity (observed)

| Field | Value | Command |
|---|---|---|
| Canonical root (AGENTS.md) | `/data/data/com.termux/files/home/XGPT` | — |
| **Live root (wins)** | `/data/data/com.termux/files/home/work/XGPT-audit` | `git rev-parse --show-toplevel` |
| Branch | `reconcile/pr11-ci-fix-2026-12` | `git branch --show-current` |
| HEAD | `b6429c15a37abf227cb95f4fb63e258512a5a175` | `git rev-parse HEAD` |
| Working tree | **clean** (`git status --short` empty, `git diff --check` exit 0) | — |
| Base branch (inferred) | `origin/main` — recent history is `Merge origin/main into reconcile/main-2026-12` | `git log` |

> The live root differs from the canonical path recorded in AGENTS.md. Per
> AGENTS.md §0, the live repository wins; this difference is recorded here and
> must be added to `XGPT-VERIFICATION-LOG.md`.

Recent history (last 15) shows reconciliation merges and CI lint repairs
(`b6429c1 ci: repair Python lint gates…`, `e56e363 feat: real PTY terminal…`).

**Provenance (recorded in `Core/README.md:3`):** "The implementation in this
checkout was built from scratch after the original-source recovery attempt
failed. It is **not** recovered Phase 09 code and is not verified as a
continuation of the historical XGPT runtime." See
`Core/docs/mobile/MOBILE-SOURCE-RECOVERY-REPORT.md`. Treat all historical
claims as historical unless re-verified against current source/tests.

## 1. Top-level layout

| Path | Purpose (verified) |
|---|---|
| `Core/xgpt_os/` | The product: single Python package (37,102 LOC). |
| `Core/frontend/` | Single React/TypeScript SPA (24,759 LOC in `src/`). |
| `Core/tests/` | 74 pytest files. |
| `Core/docs/` | Architecture/security/roadmap docs + engineering registry. |
| `Core/scripts/` | Bootstrap, `xgpt_engineering.py`, `live_smoke.py`, `verify.sh`. |
| `Core/opencode/` | **Separate experience layer**: OpenCode TUI plugins (`xgpt-hud`, `xgpt-live-models`). |
| `Core/android-companion/` | **Second Android app** (`ai.xgpt.companion`) — Shizuku + AccessibilityService. |
| `android/` | Standalone capsule (`com.xgpt.os`) — WebView **plus a bundled Python runtime**. |
| `Installer.py` | Large dependency/build/installer driver (2,800+ LOC, many `subprocess` calls). |
| `request.py` | Thin legacy entry that delegates to `launcher.main`. |
| `.github/workflows/ci.yml` | Two jobs: Python Core (ruff + pytest), PWA (lint/typecheck/test/build). |

## 2. The single Core (verified)

- **Composition root:** `Core/xgpt_os/app.py: create_app()` (line 54). It builds
  `Database`, `MemoryManager`, `KnowledgeGraph`, `ModelRouter`, `PolicyEngine`,
  `ApprovalManager`, `ExecutionGateway`, `CapabilityRegistry`, `MissionManager`,
  `IntentEngine`, `UnifiedOrchestrator`, `Autopilot`, `SelfEngineeringEngine`,
  `SelfAudit`, `SystemDiagnostics`, `PairingService`, then registers **all**
  typed actions onto one `ExecutionGateway` and attaches one `router`.
- **Uvicorn app:** `app = create_app()` at `app.py:453` — a module-level app
  consumed by `server.py: run_server()` via `uvicorn.run("xgpt_os.app:app", …)`.
- **Middleware order** (`app.py:413-419`): `RequestSizeLimit` →
  `InMemoryRateLimit` → `BrowserSecurity` → `SecurityHeaders` → `router`.
- **Lifespan** (`app.py:225`): marks interrupted missions, builds the knowledge
  graph (non-gating), optional catalog refresh, capability watcher, self-audit
  loop, dashboard-health tick; on shutdown cancels tasks, shuts down shell
  sessions and mission manager.

## 3. Entry points (verified — all converge)

| Entry | Source | Path |
|---|---|---|
| `Xgpt` / `xgpt` | `pyproject.toml [project.scripts]` → `xgpt_os.launcher:main` | `launcher.py` (2,804 LOC) |
| `python -m xgpt_os` | `__main__.py: main()` → `launcher.main` | delegates |
| `request.py` | maps `run/status/pairing-code` → `launcher.main(["serve"/…])` | delegates |
| Uvicorn | `server.py: run_server()` | `uvicorn.run("xgpt_os.app:app")` |
| Android standalone | generated `standalone.py` → `create_app(settings)` | `android/bundle_runtime.sh` |

All four Python entry points converge on `launcher.main` / `server.run_server` /
`create_app`. **No competing backend startup path was found.**

## 4. Single database (verified)

`Core/xgpt_os/database.py: Database.initialize()` (line 62):
- `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=10000`,
  `secure_delete=ON` (lines 50-65).
- Tables: `conversations, sessions, missions, messages, mission_events,
  memories, approvals, audit_log, capability_checks, model_usage, model_probes,
  shell_executions, knowledge_nodes, knowledge_edges, knowledge_meta,
  memory_versions` (lines 68-325).
- `PRAGMA user_version=10` (line 387; was v9 at audit time). FTS5 is an **optional runtime probe**
  (line 325), never a startup gate.
- Single path: `Settings.database_path = data_dir / "xgpt.sqlite3"`
  (`config.py:383`), default `~/.local/share/xgpt-os`.

## 5. The gateway / policy boundary (verified)

`Core/xgpt_os/core/policy.py`:
- `PolicyEngine.decide()` (line 192): `DENY` for unknown/forbidden/non-model-callable;
  `RESTRICTED`→DENY; `MEDIUM/HIGH`→`REQUIRE_APPROVAL`; else `ALLOW`.
- `ApprovalManager` (line 44): `create/inspect/approve/deny/consume`; single-use,
  bound to `action_id` + `canonical_hash(params)`, TTL-bounded.
- `ExecutionGateway` (line 212): `execute()` (model actor), `execute_user()`
  (owner, CSRF-checked route), `execute_user_async()`, `request_approval()`.
  Permission gate (`PermissionCenter.gate`) is **fail-closed** (lines 236-247).
- `ActionSpec` (line 177): typed id + `validate` + `handler` + `risk` +
  `model_callable` + optional `risk_fn`/`observer`.

**Registration points (all call `gateway.register`):** `app.py` lines 108-146
register terminal/environment/UI/memory/termux/shizuku/device-read/shell
actions; `core/tools.py: WorkspaceTools.register()` (line 815) registers
`workspace.*` and `opencode.delegate`; `core/user_actions.py:
register_user_actions()` registers owner record actions.

## 6. Model routing / arena layer (verified)

`Core/xgpt_os/providers/router.py` (2,479 LOC):
- `ModelRoute` (line 173) with `stream_chat` (line 218), `complete` (line 227),
  `probe` (line 236).
- `ModelRouter` (line 254): `candidates()` (968), `run()` (1801), `_invoke()`
  (2110), `refresh_catalog()` (798), `live_models()` (1245), cooldowns
  (`_remember_cooldown` 357), circuit breaker, retries, `usage_snapshot()` (2276),
  `autoroute_snapshot()` (2296), `free_tier_report()` (2396).
- Adapters: `openai_compatible.py` (base), `deepseek_web.py`, `free_tier.py`,
  `unorouter.py`, `opencode_bridge.py` (reuses the local `opencode` binary as a
  transport — a documented fallback, no token streaming).
- Streaming contract: `providers/base.py: StreamEvent` (`delta|reasoning|tool_call|done`),
  `CompletionResult`, `ProviderFailure` (normalized, no raw bodies).

## 7. Agent orchestration / events (verified)

`Core/xgpt_os/core/missions.py` (2,212 LOC):
- `MissionManager.create()` (440) → `_process()` (628) → `_run_assistant_loop()`
  (1250) / `_process_plan()` (1192).
- Tool approval: `_request_tool_approval()` (1457), `approve_pending_tool()` (1611),
  `deny_pending_tool()` (1826).
- **Resumability:** `resume_mission()` (1930) / `_resume()` (1939); interrupted
  missions are re-marked on startup (`app.py:227`).
- **Streaming:** route `/api/v1/missions/{id}/events` (`routes.py:1577`) emits
  SSE (`text/event-stream`) from `mission_events` rows; `routes.py:954 _sse()`.
- Intent: `core/intent.py: IntentEngine.analyze()` (1218) — deterministic Persian
  rules, `INTENTS` list, `IntentSpec`/`PlannedStep`; no mutation from classification.
- Orchestrator: `core/orchestrator.py: UnifiedOrchestrator.plan()` (149).

## 8. Frontend (verified)

Single SPA: `Core/frontend/src/App.tsx` (6,215 LOC) + `api.ts` (1,543 LOC).
`api.ts:1112` prefixes every call with `/api/v1`. SSE via
`createMissionEventSource` (`App.tsx:17`). Panels: chat/missions, terminal
(`TerminalPanel/PtyTerminal/ShellTerminal`), environment, system, brain,
engineering, tools, studio, overview, permission center, model credentials,
diagnostics, memory proposal. Build: Vite 8 + `tsc -b`; tests: Vitest.

## 9. Android (verified)

**`android/` (com.xgpt.os) — genuinely independent + managed runtime:**
- `AndroidManifest.xml`: `minSdk 24`, `targetSdk 34`, `allowBackup=false`,
  `usesCleartextTraffic=false`, permissions `INTERNET/ACCESS_NETWORK_STATE/
  FOREGROUND_SERVICE(_SPECIAL_USE)/com.termux.permission.RUN_COMMAND`, `<queries>`
  for Termux/Shizuku.
- `MainActivity.java` (1,096 LOC): WebView pinned to `127.0.0.1:41813`
  (`RUNTIME_HOST`/`RUNTIME_PORT` lines 42-44), offline fallback
  `file:///android_asset/offline.html`, foreign-origin → system browser.
- `RuntimeInstaller.java` (565 LOC): owns a **private Python runtime**;
  extracts `assets/runtime.zip`, starts `app/standalone.py` (which calls the
  canonical `create_app`), health-waits on ports 41813-41815, `ownsRuntime()`,
  single-use handoff token.
- `build_apk.sh`: hand-rolled aapt/javac/dx/zipalign/apksigner pipeline (no AGP
  — `dl.google.com` unreachable); ships `lib/arm64-v8a/libxgptpython.so` as a
  native launcher (linker64) to work around Android 10+ execve restrictions.
- `verify_apk.sh`: independent read-only multi-method APK verification.

**Conclusion:** the capsule is **not** a thin WebView — it bundles and runs the
real Python backend + built dashboard + project snapshot. It is a legitimate
independent application + managed runtime.

## 10. Duplicate / competing implementations (evidence)

1. **Two Android apps — companion is an unbuilt foundation (resolved).**
   `android/` (`com.xgpt.os`) is the shipping capsule. `Core/android-companion/`
   (`ai.xgpt.companion`, Kotlin, Shizuku + `XgptAccessibilityService`) is a
   **foundation only**: `XGPT-OS-0.3.0-RELEASE.md:27` states it is "به عنوان
   پایه وجود دارد ولی به Core وصل نشده و APKای ساخته نشده" (exists as a
   foundation, **not connected to Core, no APK built**); `Core/README.md:212`
   says it only inspects Core health and "Accessibility is not exposed";
   `docs/mobile/README.md:54` lists build/verify as future work. It has
   source-contract tests (`tests/test_android_contract.py`: minimal permissions,
   loopback-only network). **Not a second running backend/dashboard** — but its
   device-capability *role* overlaps the capsule conceptually (D5).
2. **Two experience layers.** React dashboard vs `Core/opencode/plugins`
   (`xgpt-hud`, `xgpt-live-models`) — separate UI surfaces over the same core.
3. **Secret patterns — largely resolved (correction).** `memory.py` uses the
   canonical `security.contains_secret` (single source). `knowledge._redact`
   (`knowledge.py:103`) **composes** `security.redact_secrets` first, then adds
   knowledge-specific label patterns on top — a documented superset, not a
   fork. Only `security._SECRET_PATTERNS` (`security.py:49`) and
   `knowledge.SECRET_PATTERNS` (`knowledge.py:75`) remain, guarded by
   `test_secret_redaction_parity.py`. (The older
   `XGPT-MASTER-ARCHITECTURE.md` "three sources" note is now stale.)
4. **Two `ShellResult` classes** with different fields (`device/shell.py`
   `exit_code` vs `device/shizuku.py` `returncode`).
5. **Duplicated micro-helpers:** `_now` (`providers/router.py`,
   `device/permissions.py`, `core/self_engineering.py`), `_now_iso`,
   `_git`, `_parse_time`.
6. **No single event bus.** Events are written to six different tables
   (`audit_log`, `mission_events`, `model_probes`, `capability_checks`,
   `shell_executions`, `model_usage`) with no shared publish/subscribe hub
   (grep for `EventBus|broadcast|asyncio.Queue` hub: none found).

## 11. Structural weaknesses vs. the target architecture

| Target requirement | Current state | Evidence |
|---|---|---|
| One Unified Gateway | **Not met** — three separate authorities: `ExecutionGateway` (mutations), `ModelRouter` (providers), `MissionManager` (agent loop). Routes call each directly. | `app.py`, `routes.py` |
| Typed contracts / correlation IDs / idempotency keys / retry budgets / structured errors | **Partial** — `ProviderFailure`/`GatewayError` exist; **no correlation IDs or idempotency keys** at the gateway boundary. `[UNCERTAIN]` — grep found none. | `providers/base.py`, `providers/router.py` |
| Arena model comparison/evaluation | **Partial** — `live_models`, `probe`, `autoroute_snapshot`, `free_tier_report`; no head-to-head A/B harness. | `providers/router.py` |
| Unified project workspace (files/deps/history/lifecycle) | **Thin** — `WorkspaceTools` (read/list/search/git_status/run_tests/build/write) rooted at repo; no dependency graph or lifecycle model. | `core/tools.py:460` |
| Canonical event + audit system | **Not met** — six event tables, no bus. | §10.6 |
| God-object avoidance | **Violated at module level** — `api/routes.py` (1,945 LOC, 96 routes) and `App.tsx` (6,215 LOC) are god modules; `launcher.py` (2,804) is a god CLI. | wc -l |

## 12. Verdict

The backend is **real, single-Core, security-gated, and well-tested** (487
backend + 103 frontend tests claimed; `git diff --check` clean). The Core's
policy/approval/device boundaries are sound and must be preserved. The primary
architectural debt is **not** duplicated backends or dashboards — it is the
**absence of one unified gateway + one event bus**, plus **god modules**
(`routes.py`, `App.tsx`, `launcher.py`) and a **second Android companion app**
whose ownership must be resolved before any refactor.

*Prepared: 2026-12-08 · revision `b6429c15` · branch `reconcile/pr11-ci-fix-2026-12`.*
