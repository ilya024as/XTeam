# ARCHITECTURE MAP — XGPT OS (as-built, 2026-12-16)

Read-only source map of the live repo
`/data/data/com.termux/files/home/work/XGPT-audit` at `main@5d0f9fd`.
Line references are from current working-tree files (uncommitted
stabilization changes included).

## 1. System view

```
            ┌───────────────────────── Android APK (com.xgpt.os) ─────────────────────────┐
            │ MainActivity (WebView + JS bridges)                                       │
            │   ├─ mode auto|bundled|external                                            │
            │   ├─ RuntimeInstaller (extract runtime.zip -> app files; spawn Python)    │
            │   └─ XgptRuntimeService (foreground importance only; START_NOT_STICKY)     │
            │ WebView → http://127.0.0.1:<41813|41814|41815> dashboard                   │
            └───────────────────────────────────────────────────────────────────────────┘
                                         │ loopback HTTP (session cookie / CSRF / handoff)
                                         ▼
Termux/Linux:  Xgpt / runit ─► Core/xgpt_os/server.py ─► xgpt_os.app:create_app() ─► Uvicorn :41813
APK bundled:   embedded CPython 3.14 ─► app/standalone.py ─► xgpt_os.app:create_app() ─► Uvicorn :41814/15

                            ┌───────────── Core (FastAPI) ─────────────┐
HTTP API  ──►  api/routes/* (97 routes)  ──►  app.state.* singletons
                                              ├─ Database (SQLite v10)
                                              ├─ UnifiedGateway (core/gateway.py)
                                              │    ├─ ExecutionGateway / PolicyEngine / ApprovalManager
                                              │    ├─ EventBus (in-process)
                                              │    ├─ ModelRouter (providers/*)
                                              │    └─ MissionManager (core/missions.py)
                                              ├─ IntentEngine / Orchestrator
                                              ├─ MemoryEngine + KnowledgeGraph
                                              ├─ CapabilityRegistry + DeviceProviders + devices/*
                                              ├─ DashboardHealth / Diagnostics / Healing / UpdateEngine
                                              └─ PairingService / session auth (security.py)
Frontend  ──►  Core/frontend (React + Vite, 14 views, built to dist)
Static    ──►  same FastAPI app serves dist + Android capsule routes
```

## 2. Backend module map (`Core/xgpt_os`)

Top-level:

- `app.py` (741 lines) — `create_app()`, lifespan, state wiring, static
  frontend mount, route registration, auth/pairing bootstrap, gateway,
  registry, devices, healing, dashboard health. Single composition root.
- `config.py` (441) — `Settings.from_env()`, `CANONICAL_PORT=41813:23`,
  `data_dir` default `~/.local/share/xgpt-os:230`, `workspace_dir =
  data_dir/shell-workspace:266-274`, `db_path = data_dir/xgpt.sqlite3:422`,
  provider validation, trusted origins, pairing TTL.
- `server.py` — Uvicorn entry shared by all launch paths.
- `runtime.py` (947) — runtime/PID/port/supervisor detection; capsule special
  case at line 843.
- `security.py` (1093) — PairingService, sessions, CSRF, trusted device,
  handoff tokens, ownership checks.
- `database.py` (1217) — SQLite schema (`PRAGMA user_version=10`), conversations,
  sessions, missions, messages, mission_events, memories, approvals, audit_log,
  capability_checks, model_usage, model_probes, shell_executions, knowledge_*,
  idempotency, memory_versions.
- `schemas.py` — API models; `_pydantic_compat.py` — Termux pydantic v1/v2 shim.
- `update_engine.py` (1126) — update/self-update pipeline.

Core (`core/`): `gateway.py` (UnifiedGateway facade, line 55),
`orchestrator.py` (typed decision facade over intent/registry/policy),
`intent.py` (IntentSpec catalogue: device.diagnose/inspect/optimize,
terminal.profile.*, assistant.introduce, device.capabilities, self.access,
self.engineering, project.audit, memory.save/update, …),
`missions.py` (tool rounds + approvals), `policy.py` (risk/action policy),
`tools.py`, `workspace_tools.py`, `repository_reader.py`, `memory.py` (569),
`knowledge.py` (809), `events.py`, `autopilot.py`, `build_center.py`,
`correlation.py`, `dashboard_health.py` (609), `diagnostics.py` (521),
`gateway_integrity.py`, `git_sync.py`, `healing.py`, `qa_gates.py` (467),
`runtime_supervisor.py` (readiness reporting only), `runtime_truth.py`,
`self_engineering.py`, `user_actions.py`, `ui_audit.py` (registered in app).

API (`api/routes/`, 97 route decorators):

`auth.py`, `brain.py` (knowledge), `build.py`, `capabilities.py` (capabilities
+ device providers), `conversations.py`, `git_sync.py`, `memory.py`,
`missions.py`, `models.py` (703; model/provider gateway status), `permissions.py`,
`qa.py`, `shell.py`, `system.py` (397), plus `_common.py`, `_router.py`,
`__init__.py` (router assembly + dependencies). `api/idempotency.py`,
`api/correlation.py` support request idempotency/tracing.

Providers (`providers/`): `discovery.py` defines known sources
(`kilo-gateway`, `local-gateway`, `pollinations`, `github-models-auto`,
`groq-auto`, `openrouter-auto`, `unorouter-auto`, `openai-auto`,
`deepseek-auto`, `opencode-bridge`, `opencode-zen`, `deepseek-web`,
`custom-auto`), `catalog.py`, `router.py`, `base.py`, `health.py`,
`cooldowns.py`, `credentials.py`, `opencode_bridge.py` (554; wraps local
OpenCode CLI), `deepseek_web.py` (453; browser-protocol transport with
`deepseek_web_pow.mjs`/`.wasm`), `free_tier.py` (471), `openai_compatible.py`
(743), `unorouter.py`, `user_providers.py`, `templates.py`.

Device (`device/`): `registry.py` (691; 21 capability IDs + probes +
remediation), `permissions.py` (539), `actions.py` (574; typed actions),
`termux.py` (923), `shizuku.py` (948), `pty_sessions.py` (560),
`terminal_intel.py` (1065), `shell.py` (712), `environment.py` (929),
`terminal*.py` support.

## 3. Frontend map (`Core/frontend`)

- Entry: `src/main.tsx` → `src/App.tsx` (very large, multi-thousand lines).
- Views (14): `overview`, `assistant`, `missions`, `gateway`, `capabilities`,
  `brain`, `engineering`, `terminal`, `environment`, `studio`, `tools`,
  `system`, `project`, `settings` (`App.tsx:98-112`; nav config `:141-165`).
  Nav grouped into "فضای کار", "ساخت و دانش", "مدل و ابزار", "تنظیمات";
  mobile primary bar restricts to assistant/overview/terminal.
- Panels/components: `OverviewPanel`, `BrainPanel`, `EngineeringIntelligencePanel`,
  `EnvironmentPanel`, `FreeTierBar`, `LiveModelsList`, `MemoryProposalCard`,
  `ModelCredentials`, `PermissionCenter`, `ProviderSetup`, `StudioPanel`,
  `SystemPanel`, `TerminalPanel`, `PtyTerminal`, `ShellTerminal`,
  `WorkspacePanel`, `AssistantRunTrace`, `ConversationManager`,
  `DiagnosticsPanel`, `ToolsPanel`, `ThinkingIndicator`,
  `ApprovalRequestCard`, `assistantViews.tsx`, `capabilitiesView.tsx`,
  `capabilityEvidence.ts`, `approval.ts`, `diagnostics.ts`, `capsule.ts`,
  `memoryEvents.ts`, `errorText.ts`, `components/*`.
- API client: `src/api.ts` (typed wrappers over `/api/v1/*`; idempotency and
  abort handling). Tests: 40 `*.test.ts(x)` files, `npm test` + lint +
  typecheck + build.

## 4. Android capsule map (`android/`)

- `android/app/src/main/AndroidManifest.xml` — versionCode 108, versionName
  0.3.2, minSdk 24, targetSdk 34; permissions INTERNET, ACCESS_NETWORK_STATE,
  FOREGROUND_SERVICE, FOREGROUND_SERVICE_SPECIAL_USE,
  `com.termux.permission.RUN_COMMAND`; exported MainActivity (launcher);
  unexported `XgptRuntimeService` (special-use FGS subtype "local loopback
  runtime server for the XGPT dashboard"); unexported `SetupResultReceiver`
  for Termux RUN_COMMAND results.
- `MainActivity.java` (1158) — WebView + loopback bootstrap; runtime modes
  (`readRuntimeMode` / `showRuntimeModeDialog` around 1208-1260); external
  link handoff; JS bridges for Termux/Shizuku/setup; lifecycle at 1353-1461;
  handoff-token launch; foreground service start/stop at ~450-463.
- `RuntimeInstaller.java` (735) — extracts `assets/runtime.zip` into app
  files (preserving `home` data dir across upgrades), selects
  linker64+`libxgptpython.so` or extracted python, sets env
  (`XGPT_DATA_DIR`, `STANDALONE_PORT`, `XGPT_HANDOFF_FILE`, `XGPT_CAPSULE`,
  optional `XGPT_ENABLE_SHELL_EXEC`), health-polls child, adopts 41813 when
  appropriate, logs.
- `XgptRuntimeService.java` (96) — silent FGS notification; `START_NOT_STICKY`;
  no supervision/restart.
- Assets: `offline.html` (15K), `runtime.version` (13B), `runtime.zip`
  (33M, 3087 entries: `bin/python3`, `lib/*` shared libs incl.
  `libpython3.14.so`, `lib/python3.14` stdlib+site-packages,
  `app/xgpt_os` 168 files, `app/standalone.py`, `app/frontend/dist` (13),
  `app/project.tar.gz` 1.75 MB / 471 entries).
- Build: `android/build_apk.sh` (no Gradle: aapt/dx/javac/zipalign/apksigner
  with local `android.jar` + device `framework-res.apk`), plus
  `android/builder/build_xgpt.sh` (upgraded reproducible builder, staged cache,
  signed traceable output) and `android/verify_apk.sh`. Gradle files
  (`build.gradle.kts`) define versionCode 108 / versionName read from Core.

## 5. Installer map (`Installer.py`)

- Steps: venv self-heal (`_ensure_venv`), dependency resolution with Termux
  fast path (pure-Python FastAPI/Pydantic v1), `_verify_imports`, dev deps,
  editable install of Core, frontend `npm ci` → typecheck/test/build (keeps
  prebuilt dist on Android failure unless skipped), launcher scripts +
  metadata (`~/.config/xgpt/install.json`).
- `--check` (read-only prereq), `--doctor`, `--install`, `--repair`,
  `--install-app`, `--skip-frontend`, `--command-dir`.
- `_install_standalone_app()` (~2142): builds via `android/build_apk.sh`,
  verifies with `verify_apk.sh` (rejects shell-only APK without
  `assets/runtime.zip` unless `XGPT_ALLOW_SHELL_ONLY_APK=1`), publishes APK,
  then three install routes: direct `pm install -r` (if already privileged),
  Shizuku `rish`, or system installer handoff.
- Launchers written: `Xgpt`, `xgpt`, `XGPT`, `Xupdate`.

## 6. Request / execution flows (critical paths)

1. **Chat turn**: frontend `api.ts` → conversations/models route → `Orchestrator`
   normalizes intent → `IntentEngine` matches `IntentSpec` → `ExecutionGateway`
   policy/approval → either model provider (via `ModelRouter` + provider
   bridges) or typed action/tool → mission/events/audit persisted → response +
   UI trace.
2. **Device capability**: `capabilities` route → `CapabilityRegistry`
   probe/remediate → device provider probe (`native_termux`, `termux_api`,
   `shizuku_rish`) → record in DB `capability_checks` + audit. Remediation is
   read-only re-probe; mutating changes stay typed actions
   (`shizuku.doze.whitelist`) through gateway + approval.
3. **APK launch**: MainActivity → RuntimeInstaller (extract/start/reuse) →
   `standalone.py` seeds workspace + issues handoff token → `create_app()` →
   Uvicorn loopback → WebView exchanges `#handoff=` for session cookie via
   `/api/v1/auth/handoff`.
4. **Model status**: `models.py` reconciles live gateway/provider status with
   `/models`; OpenCode resolves live `service.json` (port/models) without
   exposing credentials.

## 7. Dead / duplicate / drift inventory (initial)

- Stale assets: `runtime.zip` (Dec 13) and `xgpt.apk` (Dec 13) vs current
  source; latest APK output is `XGPT-OS-0.3.1-107-...` (Dec 15) while manifest
  is 108/0.3.2.
- `runtime.zip` includes `__pycache__/*.pyc` (e.g.
  `app/xgpt_os/providers/__pycache__/credentials.cpython-314.pyc`) — bloat and
  stale-bytecode risk; `project.tar.gz` contains empty `./android/keystore`
  directory entry (no keystore file) and `.env.example` only (no `.env`).
- Historical duplicate/overlapping docs in `Core/docs` (multiple
  `XGPT-*ARCHITECTURE*`, `XGPT-*ACCEPTANCE*`, `XGPT-*REPORT*`) — not pruned to
  avoid deleting user work; consolidation is a later, approval-gated task.
- `module ownership/audit` helper scripts exist under `Core/scripts`; some may
  be one-off diagnostics — verify before classifying as dead.
- `android/README.md` overstates lifecycle/recovery/port guarantees relative to
  Java code (see RUNTIME-DEPENDENCY-MAP.md §5) — must be reconciled, not
  trusted.
