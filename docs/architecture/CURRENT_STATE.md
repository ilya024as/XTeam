# Current State (as of commit `369cd36`)

This describes what exists in the repository today, with the evidence location for each claim. The companion audit is `docs/audit/REPOSITORY_AUDIT.md`; finding IDs (F-…) refer to it.

## 1. Runtime and entry points

| Entry point | Implementation | Notes |
|---|---|---|
| `Xgpt` / `xgpt` console script | `Core/xgpt_os/launcher.py:main` (line 2670) | declared in `Core/pyproject.toml` `[project.scripts]` |
| `python -m xgpt_os` | `Core/xgpt_os/__main__.py` | |
| `request.py` (root) | root script | shares the same app |
| ASGI server | `Core/xgpt_os/server.py` → `Core/xgpt_os/app.py:create_app()` (line 161) | single FastAPI app; `AGENTS.md` §3 |
| Dashboard | `Core/frontend/` (React 19, Vite) | served by the runtime on `127.0.0.1:41813` |
| Android WebView capsule | `android/` | bundles Python runtime; ports 41814–41815 |
| Android companion | `Core/android-companion/` | Kotlin, Shizuku + Accessibility, health probe |
| OpenCode plugins | `Core/opencode/plugins/` | HUD and live-models TUI plugins |

Single SQLite database: `~/.local/share/xgpt-os/xgpt.sqlite3`, schema `user_version = 10` (`Core/xgpt_os/database.py:393`). Port: `CANONICAL_PORT = 41813` (`Core/xgpt_os/config.py:20`).

## 2. Subsystems (backend)

| Subsystem | Files | Role today | Status |
|---|---|---|---|
| Intent | `core/intent.py` (`IntentEngine` 1357) | keyword/fuzzy intent classification, Persian normalisation, follow-up via `IntentContext` | works for many Persian phrases; 3 known defects (F-INTENT-1) |
| Orchestration | `core/orchestrator.py` (`UnifiedOrchestrator` 113), `core/missions.py` (`MissionManager` 593, 3,566 lines), `core/autopilot.py` (1,480 lines) | plans and runs missions | present; not mapped to the mission's Planner/Orchestrator contract |
| Team coordination | `core/agent_team.py` (ten roles, lines 63–148) | assignment, conflicts, evidence-bound completion; executes nothing | present (F-AGENT-1) |
| Policy / approvals | `core/policy.py` (`PolicyEngine` 255, `ExecutionGateway` 276, `ApprovalManager` 108) | the single mutation path (invariant I1) | present and tested |
| Facade | `core/gateway.py` (`UnifiedGateway` 55) | delegation only | present (F-CORE-2) |
| Models | `providers/router.py` (`ModelRouter` 281, 2,727 lines), `free_tier.py`, `cooldowns.py`, `health.py`, `catalog.py`, `discovery.py` | routing, cooldowns, usage, catalog discovery | present; FreeToken absent (F-ROUTER-1) |
| Provider adapters | `providers/openai_compatible.py`, `opencode_bridge.py`, `unorouter.py`, `pollinations.py`, `deepseek_web.py`, `user_providers.py`, `credentials.py` | upstream calls | present; bridge is inverted (F-ROUTER-2); web provider is unofficial (F-SEC-2) |
| Memory | `core/memory.py` (`MemoryManager` 28), `core/knowledge.py`, `core/project.py` | conversation and project memory, knowledge graph (invariant I9: derived) | present |
| Device | `device/shizuku.py` (`ShizukuRishAdapter` 92), `device/termux.py` (`TermuxAPIAdapter`), `device/shell.py` (`classify_command`), `device/pty_sessions.py` (`PtySessionManager` 391), `device/terminal_intel.py`, `device/environment.py`, `device/permissions.py`, `device/registry.py` | Android/Termux capability probes, typed shell actions, terminal sessions | present; Shizuku call paths need review (F-DEV-1) |
| Runtime control | `runtime.py` (`detect_service` 354), `core/runtime_supervisor.py` (`RuntimeSupervisor` 41), `launcher.py` runtime commands | runit detection, PID handling, health snapshot | present, spread across three files (F-RUNTIME-1) |
| Self-repair | `core/healing.py`, `core/self_engineering.py` (`SelfHealingEngine` 978, 1,948 lines), `core/self_audit.py`, `core/qa_gates.py` | diagnosis and proposals | present; recovery loop is not a single controller |
| Diagnostics / verify / backup | `launcher.py`: `_cmd_doctor` 1655, `_cmd_verify` 1774, `_cmd_repair` 1871, `_cmd_backup` 2623, `_cmd_import_legacy` 2646 | operator commands | present |
| Update | `update_engine.py` (`UpdateEngine` 359), `update_render.py` | self-update | present |
| Security | `security.py` (1,093 lines), `api/idempotency.py`, `api/correlation.py` | auth, CSRF, redaction | present |

## 3. Dashboard and UI

- `Core/frontend/src/`: 45 source modules (plus 40 test modules) including `App.tsx`, `ConversationManager.tsx`, `TerminalPanel.tsx`, `PtyTerminal.tsx`, `ShellTerminal.tsx`, `SystemPanel.tsx`, `ProviderSetup.tsx`, `PermissionCenter.tsx`, `MissionTelemetryPanel.tsx`, `WorkspacePanel.tsx`, `StudioPanel.tsx`, `EnvironmentPanel.tsx`.
- Persian/RTL: `mobileRtl.test.ts` exists; font stack `Vazirmatn, "Noto Sans Arabic", …` (`styles.css:3`).
- Tests: 40 `*.test.ts(x)` files (Vitest).
- Not verified in this audit: `npm test`, `npm run lint`, `npm run typecheck`, and the production build. They require the Node/npm install of `Core/frontend`, which was not performed.

## 4. Android

| Aspect | `android/` (`com.xgpt.os`) | `Core/android-companion/` (`ai.xgpt.companion`) |
|---|---|---|
| Language | Java | Kotlin |
| minSdk / targetSdk | 24 / 34 | 26 / 35 |
| Role | WebView over `127.0.0.1:41813`; bundled runtime (`RuntimeController`, `RuntimeInstaller`, `XgptRuntimeService`, `BootReceiver`) | health client, Shizuku status, Accessibility service (declared restricted: no window content, no gestures) |
| Shizuku | in `MainActivity.java`, `RuntimeInstaller.java` | `ShizukuCapabilityAdapter.kt` |
| Build | `android/build_apk.sh`, `bundle_runtime.sh`, `verify_apk.sh`, `builder/*` | `Core/android-companion/build.gradle.kts` |
| CI | `.github/workflows/android-native.yml` | none found |

Device behaviour of both apps is **UNVERIFIED** (no device in the sandbox).

## 5. Installers, scripts, verification

| Script | Purpose | Notes |
|---|---|---|
| `Installer.py` (root) | full installer incl. standalone APK path (`_install` 1696, `_install_standalone_app` 2142) | 2,480 lines |
| `request.py` (root) | request helper for the shared app | |
| `Core/scripts/bootstrap-ubuntu.sh` | clones and installs into `~/XGPT`, opt-in flags `--system-deps`, `--yes`, `--add-to-path` | prompts before package/PATH changes |
| `Core/scripts/bootstrap-termux.sh` | Termux equivalent | |
| `Core/scripts/install-opencode-termux.sh` | installs OpenCode via `pkg`/`.deb`; **writes `~/.config/opencode/cli.json`** | F-OC-2 |
| `Core/scripts/verify.sh` | full gate: backend tests, frontend build, live smoke; stops and restarts the service | uses `Core/scripts/xgpt_gates.py` |
| `Core/scripts/xgpt-watchdog.sh` | runit watchdog revive logic | Termux only |
| `scripts/bootstrap/preflight.sh` | **new in this milestone**: read-only host gate with JSON report | see `tests/unit/test_preflight.py` |

## 6. Testing and CI

- Backend: `Core/tests/` (111 modules); `Core/pyproject.toml` configures pytest. Full run is long (it exceeded 15 minutes in this sandbox). Result: see `docs/audit/TEST_EVIDENCE.md`.
- Lint: `ruff` and `pyflakes` (`AGENTS.md` §4).
- CI (`.github/workflows/ci.yml`): Python 3.11 + Node 22; runs `Xgpt --help`, ruff, pytest, frontend lint/typecheck/test/build.
- New root-level tests: `tests/unit/test_preflight.py` (stdlib `unittest`, no dependencies).

## 7. What does not exist

- MCP (F-MCP-1).
- FreeToken integration of any kind (F-ROUTER-1, F-FT-2).
- A managed OpenCode engine with project-scoped config (F-OC-1, F-OC-2).
- Recovery controller with a bounded repair loop and rollback (`core/healing.py` exists; no bounded loop with backups was found; treat as UNVERIFIED until read in full).
- Persian-native planner beyond keyword scoring (F-INTENT-1).
- The mission's installer scripts under `scripts/install|upgrade|repair|backup|diagnostics|verify` (F-INSTALL-1).
