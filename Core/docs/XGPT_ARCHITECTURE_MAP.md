# XGPT Architecture Map — source-audited

**Audit date:** 2026-12-17 (UTC) · **Checkout:** `Ily024/XGPT`, branch `arena/7cba36f4-xgpt`, HEAD `347e9a97321297ca08a14fc6955b1171490e03d2` (`fix: tighten model status probe timeouts`).

> Evidence is the current checkout unless called out as a historical, owner-authored report. This is a source audit, not a claim that the installed APK or the owner's Termux/Ubuntu/device was tested. The checkout has no tracked generated `runtime.zip` or APK.

## System identity and layout

- Git remote is `https://github.com/Ily024/XGPT.git`; top-level repo identity is XGPT.
- `Core/` is the product core: Python package `Core/xgpt_os`, React/TypeScript PWA in `Core/frontend`, tests under `Core/tests`, engineering scripts and an extensive documentation corpus under `Core/docs`.
- `android/` is the Android capsule: Java `WebView` Activity, app-owned runtime installer/controller, optional foreground service and bootstrap receivers. It is not a Kotlin app and does not contain the runtime bundle in the tracked tree.
- `Core/android-companion/` is a separate Kotlin/AndroidX-adjacent capability companion experiment (Shizuku API dependency, accessibility service). It is not the principal APK module wired by `android/` and must not be treated as part of the production execution path without an integration/build proof.
- `Installer.py`, `request.py`, `Core/xgpt_os/launcher.py` and `server.py` support installation/launch. `server.run_server()` runs Uvicorn against `xgpt_os.app:app`; `app.py:create_app()` is the composition root.
- Python package metadata is in `Core/pyproject.toml`; JS workspace and lockfile in `Core/package.json` / `Core/package-lock.json`; Android configuration in `android/*.gradle.kts`, `android/app/build.gradle.kts`, and shell build scripts.

## Dependency and request map

```text
Android capsule (MainActivity / WebView)
  └─ loopback HTTP to 127.0.0.1:41813 (canonical Core; bundled fallback uses 41814/41815)
       └─ Core FastAPI app (server.py → app.py:create_app)
            ├─ middleware: request size, in-memory rate limit, browser/CORS+CSRF,
            │              security headers, correlation ID, idempotency
            ├─ /api/v1 route package (one APIRouter; 106 OpenAPI paths / 115 operations
            │  in an isolated app constructed from this checkout)
            └─ process-scoped objects
                ├─ UnifiedGateway → ExecutionGateway / PolicyEngine / ApprovalManager
                ├─ ModelRouter → provider adapters, catalogs, cooldowns, usage/probes
                ├─ MissionManager → orchestrator / intent / tool loop / EventBus
                ├─ Database → SQLite (conversations, missions, messages, approvals,
                │              memory/knowledge, provider probes/usage, audits, etc.)
                ├─ MemoryManager + KnowledgeGraph
                ├─ CapabilityRegistry + PermissionCenter + device adapters
                ├─ WorkspaceTools / RepositoryReader / ShellService / PTY manager
                ├─ diagnostics, healing, self-audit, self-engineering, QA/build/update
                └─ static built frontend served from Core/frontend/dist when present

React (main.tsx → App.tsx and panels)
  └─ api.ts, same-origin /api/v1 calls; SSE for mission, QA and PTY event streams

Chat journey:
  UI → POST /api/v1/missions → MissionManager → orchestrator/intent
     → UnifiedGateway.models (ModelRouter) → adapter (HTTPX OpenAI-compatible,
       OpenCode CLI bridge, or special adapter) → persisted mission/messages/events
     → SSE to UI. Tool calls → typed ExecutionGateway → policy + permission +
       matching approval → action handler → sanitized result/event.

LiteLLM interop (optional/conditional):
  LiteLLM client → POST /api/v1/local-bridge/v1/chat/completions (Bearer key)
     → same in-process ModelRouter, filtered to opencode-bridge only
     → OpenCode CLI → OpenCode Zen. This is not an embedded LiteLLM server.
```

## Execution boundaries

### Python service
`Core/xgpt_os/app.py` creates a single in-process DB, router, gateway, managers, device registry and dependency graph; lifespan performs provider startup/catalog work and schedules health/self-audit loops outside tests. `Core/xgpt_os/server.py` loads `Core/.env` without overriding existing process environment and binds according to Settings (loopback enforced in `config.py`). `launcher.py` is the CLI and runtime controller; `runtime.py` reconciles health, PID, ports and supervisor records. `Installer.py` is a separate, owner-invoked setup/build/update surface.

### API
One `/api/v1` router split by domain: `auth`, `brain`, `build`, `capabilities`, `conversations`, `git_sync`, `local_bridge`, `memory`, `missions`, `models`, `permissions`, `qa`, `shell`, `system`; `routes/__init__.py` adds `/views/integrity`. Public endpoints are limited to auth bootstrap/pair/handoff/status and health, plus the explicitly shared-key local bridge. Most other endpoints require session cookies; writes are checked by browser security middleware for CSRF. The exact path/method inventory and OpenAPI-derived schemas are in `XGPT_API_SECURITY_AUDIT.md`.

### Model Router
`providers/router.py` is the authoritative XGPT route selector and executor, currently coupled directly to OpenAI-compatible HTTP adapters and optional bridges. `providers/discovery.py` detects configured provider keys and opt-in providers; with no explicit providers and no named credentials, discovery returns no external provider. `XGPT_PROVIDERS_JSON` overrides automatic detection. `providers/catalog.py` translates catalogs/capabilities; `health.py` provides retry/circuit/usage records; `cooldowns.py` persists cooldown snapshots; the router writes usage/probes to SQLite and enforces bounded model choice and fallback. `core/gateway.py` presents this as the unified model/control boundary.

### Data / project intelligence
`database.py` initializes SQLite schema and additive migrations; it is both operational store and evidence store. Conversations/missions/messages/events, approvals/audit, capability checks, model usage/probes, shell execution history and knowledge graph are persisted. Memory is a separate user-authored content path with version/restore semantics. Project DNA/intelligence is built by `core/project.py`, `repo_intel.py`, `provenance.py`, and knowledge graph; these are not a second runtime or a second agent core.

### Agent/orchestration and permissions
`core/intent.py`, `orchestrator.py`, and `missions.py` make the intent/planning/tool loop. Registered tool/actions flow through `core/policy.py` `ExecutionGateway`, `PolicyEngine`, `ApprovalManager`; `device/permissions.py` adds an OS capability/consent gate. `core/tools.py`, `device/actions.py`, and device/runtime adapters provide actual handlers. Frontend approval cards are UX for the API's server-side approval record, not the authority itself.

### Android/runtime variants
The Java capsule launches an embedded Python runtime if an asset bundle exists, or may connect to an external canonical runtime. `RuntimeInstaller.java` reserves 41814/41815 for bundled fallback and prefers 41813 canonical Core; `MainActivity.java` handles UI/bridges; `RuntimeController.java` scopes process supervision; `XgptRuntimeService.java` is an importance/foreground service wrapper. Android code comments describe these roles, but this source audit did not install/build/run it. Termux / PRoot and Ubuntu scripts are optional adapters and engineering/bootstrap workflows, not Python Core requirements.

## Configuration precedence (source-confirmed)

1. OS/process environment values prevail over stored provider-key file: `providers/credentials.py` loads stored values only if env var is empty.
2. `Core/.env` loads with `override=False` in `server.py`, so pre-existing environment variables win.
3. A nonempty `XGPT_PROVIDERS_JSON` defines explicit providers and prevents automatic named-key discovery; curated user providers are then additive but cannot duplicate provider IDs / key env names.
4. Otherwise `discover_providers()` enables a known provider only when its credential exists or its explicit opt-in flag is set. Kilo/Pollinations/OpenCode bridge have opt-in rules; no credentials in `.env.example` means it does not prove a default model works.
5. Per-provider model overrides come from named `XGPT_*_MODEL` environment variables; provider defaults are seeds, not verification evidence.

## Redundancy, dormant code and contradictions

- **Primary runtime identity is Python FastAPI, not Android-native AI.** There are two Android project directories, but only `android/` is the capsule source and `Core/android-companion/` is separate/unproven integration. Avoid adding a second core.
- There are layered router facades (`ModelRouter` and `UnifiedGateway.models`) by design; preserve one selection authority. Historical LiteLLM documentation/configs describe an owner-hosted external process, not a declared Python dependency or bundled server.
- OpenCode has two separate relationships: status/introspection in `xgpt_os/opencode.py` and the model bridge in `providers/opencode_bridge.py`. The bridge invokes the CLI in an isolated scratch directory, not a normal project session; do not equate the historical security-policy provider error with XGPT shell permissions.
- `request.py` is a legacy convenience entry point; comments in `server.py` state it shares the same server. Keep it only while tests/docs show callers.
- Frontend has 14 registered view IDs (and 3 primary daily navigation destinations); the product shell already attempts to hide secondary features contextually. The number of implementation panels is not proof that every panel is primary navigation.
- Several docs are point-in-time reports with older branch hashes, paths, runtime statuses and counts. Current source/tests on this branch take precedence. In particular, do not copy `/data/data/...` observations or hardware verification into a claim about this sandbox.

## Observed verification in this audit

- Isolated FastAPI app generated OpenAPI: **106 paths / 115 operations**.
- Python: local editable dev environment installed; focused provider/config/gateway/OpenCode-bridge/local-bridge tests passed. Full suite was stopped by the 10-minute tool ceiling after 48% progress; no total pass claim.
- Ruff reported one existing `I001` import-order failure at `Core/xgpt_os/api/routes/local_bridge.py:14`.
- Frontend `typecheck`, `lint`, `build` passed (build warns the main JS chunk is 640.40 kB minified, above the 500 kB threshold).
- Vitest output showed 40 files / 229 tests pass but process exited nonzero because an unhandled rejection reported `TypeError: api.gatewayProviders is not a function` from `WorkspacePanel.tsx`. The component calls `gatewayProviders`, `api.ts` defines it, and the sole `WorkspacePanel.test.tsx` mock omits that method; the test fixture is the confirmed cause. Add a complete mock and explicit failure-state assertions.
- No live provider, LiteLLM server, OpenCode executable/auth, Termux, Ubuntu PRoot, Android build/device, or APK was available/verified here.

## Evidence entry points

`Core/xgpt_os/app.py`, `server.py`, `config.py`, `database.py`, `security.py`, `core/{gateway,missions,orchestrator,intent,policy,memory,knowledge,self_audit,self_engineering,diagnostics,healing}.py`, `device/{registry,permissions,shell,pty_sessions,termux,shizuku}.py`, `providers/{router,discovery,catalog,health,openai_compatible,opencode_bridge}.py`, `api/routes/*.py`, `frontend/src/{App,api,WorkspacePanel}.tsx`, Android files listed above, `.github/workflows/*.yml`, `Core/docs/XGPT-VERIFICATION-LOG.md` (historical/live owner evidence, not sandbox evidence), and the verification ledger in `XGPT_TEST_STRATEGY.md`.
