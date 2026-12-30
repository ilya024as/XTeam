# Repository Audit (Mission 0)

- **Audited checkout:** branch `arena/6a484a80-xteam`, commit `369cd36` (single "Initial commit"), clean working tree at start.
- **Audit host:** Arena sandbox, `x86_64`, Debian 12, Node 22.22.3, npm 10.9.8, Python 3.11.2, Git 2.39.5.
- **Target device (not available here):** POCO X7 Pro, Android 17 / HyperOS, ARM64, Termux + Andronix Debian 13, Node 20.19.2, Python 3.13.5, Git 2.47.3.
- **Method:** file inventory, reading of manifests, workflows, and security docs, grep-level code search, a line-number check of every citation below, a backend test baseline, and a behavioural probe of the Persian intent engine.

Each finding has a status:

- **VERIFIED**: observed in source, test, or a command run in this audit.
- **DOC-ONLY**: stated in documentation and not confirmed in source.
- **UNVERIFIED**: could not be checked from this sandbox.

## 1. Inventory

| Area | Location | Size / notes |
|---|---|---|
| Python backend ("Core") | `Core/xgpt_os/` | 94 Python files, 47,921 lines; `app.py:161 create_app()` |
| Dashboard (PWA) | `Core/frontend/` | React 19 / TypeScript / Vite; 45 source modules and 40 test modules under `src/` incl. `PtyTerminal.tsx`, `ShellTerminal.tsx`, `TerminalPanel.tsx` |
| Android app A | `android/` | package `com.xgpt.os`, minSdk 24, targetSdk 34; WebView capsule that bundles its own Python runtime |
| Android app B | `Core/android-companion/` | package `ai.xgpt.companion`, minSdk 26, targetSdk 35; Kotlin; Shizuku + Accessibility adapters |
| OpenCode plugins | `Core/opencode/plugins/xgpt-hud/`, `xgpt-live-models/` | TUI plugins with unit tests |
| OpenCode engineering commands | `.opencode/commands/*.md` (repo root) | engineering-loop commands for developers, not the product |
| Installers | `Installer.py` (2,480 lines), `request.py`, `Core/scripts/bootstrap-{ubuntu,termux}.sh`, `Core/scripts/install-opencode-termux.sh`, `android/build_apk.sh`, `android/bundle_runtime.sh` | several overlapping install paths |
| Verification | `Core/scripts/verify.sh`, `Core/scripts/xgpt_gates.py`, `Core/scripts/xgpt_runtime_verify.py`, `launcher.py:_cmd_verify` (line 1774) | |
| Watchdog | `Core/scripts/xgpt-watchdog.sh` | runit-based, Termux only |
| Tests | `Core/tests/` | 111 test modules; `pyproject.toml` `testpaths = ["tests"]` |
| Docs | `Core/docs/` | 83 Markdown files, many overlapping (see F-DOC-1) |
| CI | `.github/workflows/ci.yml`, `android-native.yml`, `release.yml` | CI uses Python 3.11 and Node 22 |

## 2. Findings

### F-ARCH-1 — One canonical backend exists; the mission's target layout does not yet exist
- **Status:** VERIFIED.
- **Evidence:** `AGENTS.md` §3 names `Core/xgpt_os/app.py → create_app()` as canonical. `Core/xgpt_os/config.py:20` sets `CANONICAL_PORT = 41813`; `config.py:230` sets the data dir `~/.local/share/xgpt-os`.
- **Implication:** the mission's `~/work/XGPT/{core,providers,opencode,android,runtime,...}` tree must be mapped onto this existing layout, not created beside it. See `docs/migrations/MIGRATION_PLAN.md`.

### F-CORE-1 — Policy and execution gateway already exist and are the correct authority
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/core/policy.py`: `ApprovalManager` (line 108), `PolicyEngine.decide` (line 256; denies `RESTRICTED`, requires approval for `MEDIUM`/`HIGH`, denies model actors on non-model-callable actions), `ExecutionGateway` (line 276) with `execute`, `execute_user`, `execute_user_async`.
- **Invariants:** `Core/docs/XGPT-SECURITY-INVARIANTS.md` I1–I12 (I1 single mutation path; I4 model actors cannot run MEDIUM/HIGH; I5 device mutations are proposal-only).
- **Assessment:** this is the foundation the mission's "Execution Gateway" requires. Keep it. Do not add a second gateway.

### F-CORE-2 — `UnifiedGateway` is a facade, not a second gateway
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/core/gateway.py:55` `UnifiedGateway` is documented as "Delegation only" and routes to `ExecutionGateway`, `ModelRouter`, and `MissionManager`.

### F-ROUTER-1 — One large model router exists; FreeToken is not yet integrated
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/providers/router.py` (2,727 lines): `ModelRouter` at line 281, `candidates()` at 1038, `_route_score()` at 1006, `run()` at 1954, `_record_failure()` at 2444, `usage_snapshot()` at 2514. Supporting modules: `free_tier.py`, `cooldowns.py`, `health.py`, `catalog.py`, `discovery.py`, `openai_compatible.py` (757 lines), `unorouter.py`, `pollinations.py`, `deepseek_web.py`, `user_providers.py`, `credentials.py`.
- **Strengths already present:** cooldowns, persisted cooldowns, probes, free-tier ledger, failure classification, usage accounting, live catalog discovery.
- **Gap versus the mission:** no circuit breaker with explicit state, no session affinity, no model-switch audit trail found (`grep` for `affinity`/`circuit` not performed exhaustively; treat as UNVERIFIED until checked), and no tool-call capability test gate (the mission's "HTTP 200 is not proof" rule).
- **FreeToken:** `grep -ri freetoken` finds **no code** in `Core/xgpt_os/`, `Core/frontend/`, `android/`, or `scripts/`. It appears only in `Core/docs/XGPT-GITHUB-RECONCILIATION.md`, `XGPT-VERIFICATION-LOG.md`, and `XGPT-ENGINEERING-REGISTRY.json`. See F-FT-2.

### F-ROUTER-2 — The bridge runs OpenCode as a *model provider*, the inverse of the target
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/providers/opencode_bridge.py`: `OpenCodeBridgeProvider` (line 328) calls the `opencode` binary with `run --standalone --agent plan --model opencode/<model>` (argv built around lines 419–436, subprocess at 440). Its config home is a temp dir set by `XGPT_OPENCODE_BRIDGE_DIR` (`_bridge_config_home`, line 308).
- **Assessment:** in the target design OpenCode is an execution engine that XGPT directs, and it must not be a model source that XGPT calls back into. This bridge should be retired or demoted during the OpenCode migration (Mission 3), after its behaviour is covered by tests.

### F-OC-1 — OpenCode detection and status
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/opencode.py`: `OpenCodeStatus` (line 21), `_probe()` (line 95) uses `shutil.which("opencode")` (line 96) and a state file. There is no version pinning and no checksum verification.

### F-OC-2 — The Termux OpenCode installer writes to the user's global OpenCode config
- **Status:** VERIFIED.
- **Evidence:** `Core/scripts/install-opencode-termux.sh` writes `$OC_CFG_DIR/cli.json` (lines 232–237) under `~/.config/opencode/`, with `--skip-config` as the opt-out (line 33).
- **Conflict:** `AGENTS.md` and the mission both forbid a global overwrite of `~/.config/opencode`. This must be fixed before the new engine is installed. The migration must leave the global config untouched and use project-scoped config (see `docs/migrations/MIGRATION_PLAN.md`).

### F-OC-3 — OpenCode plugins are present and tested
- **Status:** VERIFIED (source); plugin behaviour on device UNVERIFIED.
- **Evidence:** `Core/opencode/plugins/xgpt-hud/{lib.ts,tui.tsx,lib.test.ts}` and `xgpt-live-models/{...}`.

### F-INTENT-1 — Persian intent engine works for some inputs and fails others
- **Status:** VERIFIED by a probe run in this audit (`IntentEngine().analyze(text, IntentContext())`).
- **Evidence** (`Core/xgpt_os/core/intent.py`, `IntentEngine` at line 1357; keyword/fuzzy scoring at lines 216–265):

| Mission example | Result | Verdict |
|---|---|---|
| «ببین چرا شیزوکو وصل نمیشه» | `device.diagnose` (0.98) | correct |
| «خودت مشکل رو پیدا کن و درستش کن» | `self.engineering` (0.67) | correct |
| «ترمینال رو از داخل برنامه بالا بیار» | `terminal.profile.audit` (0.67) | wrong-ish: should open the terminal |
| «این فایل‌ها رو دست نزن» | `tool.run` (0.67) | **wrong, and dangerous**: a prohibition is read as a run request |
| «بدون پاک کردن پروژه، خطا رو رفع کن» | `filesystem.delete` (0.92) | **wrong, and dangerous**: negation ignored |
| «مدل رایگان بعدی رو امتحان کن» | `general.chat` (0.35) | wrong: no model/provider-switch intent exists |
| «مرحله قبلی رو ادامه بده» (no context) | `general.chat` (0.10) | expected without context; continuation with `IntentContext(last_intent=...)` works |

- **Regression tests:** `Core/tests/test_persian_mission_cases.py`. Passing: 4 (correct cases plus continuation with context). Strict `xfail`: 3 (F-INTENT-2, -3, -4). The xfail markers are removed when the defect is fixed.
- **Other Persian coverage:** `test_intent.py` (20 Persian lines) and `test_intent_routing.py` (48). Persian font: `Core/frontend/src/styles.css:3` uses Vazirmatn with fallbacks.

### F-INTENT-2 — (see F-INTENT-1) prohibition mapped to a mutating intent
### F-INTENT-3 — (see F-INTENT-1) negation ignored on a destructive phrase
### F-INTENT-4 — (see F-INTENT-1) no model/provider-switch intent

### F-AGENT-1 — Ten coordination roles, no execution agents
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/core/agent_team.py` lines 63–148 define exactly ten roles: `chief_orchestrator`, `architect`, `core_engineer`, `runtime_engineer`, `android_engineer`, `gateway_engineer`, `frontend_engineer`, `security_engineer`, `qa_engineer`, `repository_engineer`. Its docstring states it "executes nothing"; a task completes only with evidence through `complete_task()` (line 398).
- **Gap versus the mission's twelve roles:** missing `Persian Intent Agent`, `Planner Agent`, `Terminal Engineer`, `Provider Engineer`, `MCP Engineer`, `Recovery Agent`, and `Debian/Linux Engineer` as distinct roles. Roles that exist have different keyword sets, which is good, but there is no per-role tool permission set.

### F-MCP-1 — No MCP subsystem
- **Status:** VERIFIED. `grep -ri mcp` over `Core/xgpt_os`, `Core/frontend/src`, `android/`, and `Core/android-companion/` returns no MCP code.

### F-DEV-1 — Shizuku adapter uses `rish`, a shell path through Shizuku
- **Status:** VERIFIED (source); safety of every call path UNVERIFIED.
- **Evidence:** `Core/xgpt_os/device/shizuku.py`: `ShizukuRishAdapter` (line 92); `_run()` (line 181) starts `rish` with a DEX class path; `probe_readonly()` (line 442) runs read-only probes.
- **Required review (Mission 9):** confirm that every `_run` call is either read-only or behind `ExecutionGateway`, per invariant I5.

### F-DEV-2 — Termux-only device layer with fixed probes
- **Status:** VERIFIED.
- **Evidence:** `Core/xgpt_os/device/termux.py` (923 lines, `TermuxAPIAdapter`), `device/shell.py` (718 lines, `classify_command`), `device/pty_sessions.py` (`PtySessionManager`, line 391), `device/terminal_intel.py` (1,065 lines). Shell execution is typed and classified, per invariant I2.

### F-ANDROID-1 — Two competing Android applications
- **Status:** VERIFIED.
- **Evidence:** `android/` (`com.xgpt.os`, minSdk 24, targetSdk 34, WebView capsule, `RuntimeController.java`, `RuntimeInstaller.java`, `XgptRuntimeService.java`, `BootReceiver.java`) and `Core/android-companion/` (`ai.xgpt.companion`, minSdk 26, targetSdk 35, Kotlin, `ShizukuCapabilityAdapter.kt`, `AccessibilityCapabilityAdapter.kt`, `CoreHealthClient.kt`).
- **Overlap:** both talk to Shizuku and both report Core health. Two package IDs mean two installs on the user's device.
- **Decision required:** keep `android/` as the product app (it is the one that bundles the runtime and ships an APK pipeline) and fold the companion's Shizuku/accessibility adapters into it, or the reverse. Recorded in the migration plan as an open decision.

### F-ANDROID-2 — Runtime bundling and port choice
- **Status:** VERIFIED (source); device behaviour UNVERIFIED.
- **Evidence:** `android/README.md` describes `RuntimeInstaller` starting the bundled runtime on the first free port of 41814–41815 and adopting 41813 only after a health probe. The constitution (`Core/docs/XGPT-PRODUCT-CONSTITUTION.md`) calls 41814 a "historical OpenCode engine port". Port reuse for a non-OpenCode service is confusing and must be documented or changed.

### F-INSTALL-1 — Several installers with overlapping responsibility
- **Status:** VERIFIED.
- **Evidence:** `Installer.py:1696 _install()`, `Installer.py:2142 _install_standalone_app()`, `request.py`, `Core/scripts/bootstrap-ubuntu.sh` (clones `git@github.com:ilya024as/XGPT.git` into `~/XGPT`, prompts before apt/PATH changes), `Core/scripts/bootstrap-termux.sh`, `launcher.py:_install_termux_service` (line 2061).
- **Mission-required scripts absent:** `scripts/install/install-xgpt.sh`, `scripts/upgrade/upgrade-xgpt.sh`, `scripts/repair/repair-xgpt.sh`, `scripts/backup/backup-xgpt.sh`, `scripts/diagnostics/xgpt-doctor.sh`, `scripts/verify/verify-xgpt.sh`. Equivalent behaviour exists as launcher subcommands: `_cmd_doctor` (1655), `_cmd_verify` (1774), `_cmd_repair` (1871), `_cmd_backup` (2623), `_cmd_import_legacy` (2646).
- **Done in this milestone:** `scripts/bootstrap/preflight.sh` (read-only gate, JSON report). See `tests/unit/test_preflight.py`.

### F-RUNTIME-1 — Runtime supervision exists in three places
- **Status:** VERIFIED (presence); overlap degree UNVERIFIED.
- **Evidence:** `Core/xgpt_os/runtime.py` (`detect_service` line 354, runit detection, PID scan), `Core/xgpt_os/core/runtime_supervisor.py` (`RuntimeSupervisor` line 41, status snapshot), and `launcher.py` (`_cmd_runtime`, PID file handling lines 205–283). The mission's "single service manager" should consolidate these; consolidation is a later milestone with tests first.

### F-SEC-1 — Security invariants are documented and tested
- **Status:** VERIFIED (documents); enforcement by tests partially verified (see `TEST_EVIDENCE.md`).
- **Evidence:** `Core/docs/XGPT-SECURITY-INVARIANTS.md` I1–I12. Tests named there include `test_device_security_invariants.py`, `test_user_actions_gateway.py`, `test_memory_gateway.py`, `test_approval_flow.py`.

### F-SEC-2 — Unofficial web-session provider
- **Status:** VERIFIED (source); risk review required.
- **Evidence:** `Core/xgpt_os/providers/deepseek_web.py` (453 lines) with `deepseek_web_pow.mjs` and `deepseek_web_pow.wasm`, plus `providers/DEEPSEEK_WEB_NOTICE.md`. This is an unofficial integration. It must stay opt-in and must not be a default route for the mission's routing policy.

### F-SEC-3 — Secrets are kept out of Git
- **Status:** VERIFIED.
- **Evidence:** `.gitignore` ignores `.env`, `.env.*` (except `.env.example`), `*.sqlite3`, `/Core/data/`, `/Core/.local/`, `*.jks`, `*.keystore`. `git check-ignore` confirms `.env.local` is ignored.

### F-SEC-4 — FreeToken secret paths (for Mission 4)
- **Status:** DOC-ONLY for the paths listed here; VERIFIED against upstream source at `a35bcf9`.
- **Evidence (upstream):** `.env.example` defines `DATABASE_URL=pglite:./.data/pglite`, `VAULT_MASTER_KEY`, `AUTH_SECRET`, `AUTH_GOOGLE_*`, `AUTH_DEV_LOGIN`. Provider keys are "encrypted with your own `VAULT_MASTER_KEY`" (`SECURITY.md`). `src/db/lock.ts` writes a `<dir>.lock` file for the single-process PGlite database.

### F-DOC-1 — Documentation sprawl
- **Status:** VERIFIED.
- **Evidence:** 83 Markdown files under `Core/docs/`. Overlapping titles include `TECHNICAL-DEBT-REPORT.md` and `TECHNICAL_DEBT_REGISTER.md`, `ARCHITECTURE_AUDIT.md` and `XGPT_ARCHITECTURE_MAP.md`, `DASHBOARD.md` and `UI.md`, plus several `XGPT-*-REPORT.md` snapshots. The mission's new docs must be the single current source; older reports stay as history.

### F-CI-1 — CI runtime versions differ from the target device
- **Status:** VERIFIED.
- **Evidence:** `.github/workflows/ci.yml` uses Python 3.11 and Node 22 (`actions/setup-node` `node-version: "22"`). The target device uses Python 3.13.5 and Node 20.19.2. Node 20.19.2 is below Node 22; FreeToken requires Node 20.9+ (`install.sh`), so it is compatible on paper. This must be tested on the device.

### F-FT-1 — FreeToken upstream is a Next.js/TypeScript gateway, not a Python package
- **Status:** VERIFIED against upstream `a35bcf917b95aa95315f473a71fe48ec1d4d9fb8` (`master`, latest commit "V-Run 0.2.1: ask_user questions, skills.sh install, release pipeline").
- **Facts:** package `free_token` v0.1.0, MIT License (`LICENSE`, "Copyright (c) 2026 FreeToken contributors"), Next.js 16.4.2, React 19.3.0, Drizzle ORM, PGlite, Auth.js v5, Vitest 5, `engines` not declared; README requires Node.js 20.9+. Scripts: `dev`, `build`, `start`, `cli` (`bin/freetoken.mjs`), `desktop` (V-Run, Electron, separate `desktop/` package), `test`.
- **Endpoints:** README documents OpenAI Chat Completions `/api/v1/chat/completions`, Responses `/api/v1/responses`, and Anthropic `/api/v1/messages`, with streaming and tool use. Models `auto-smart` and `auto-fast` appear in `src/app/chat/chat.tsx:305-306` and `src/anthropic/translate.ts:26-29`.
- **Providers claimed by upstream:** Gemini, Groq, OpenRouter, NVIDIA, Cloudflare, Cohere, GitHub Models (README). Availability depends on each user's credentials and quota. None is assumed free in XGPT without current evidence.

### F-FT-2 — Upstream installer and CLI cannot be used as-is
- **Status:** VERIFIED.
- **`install.sh`:** a `curl … | bash` one-liner that clones into `$HOME/freetoken`, runs `npm install`, and then `exec npm run dev`. The mission forbids blind remote script execution. XGPT must pin the commit and run its own steps.
- **`bin/freetoken.mjs:20`:** `CONFIG_PATH = join(homedir(), '.freetoken', 'config.json')` is hardcoded. No environment override exists (`grep process.env` in `bin/` and `src/cli/` shows no config-path variable). An override is needed for isolation, and it must be a small, backward-compatible patch, with tests, carried in XGPT.
- **`bin/freetoken.mjs:27-30`:** the CLI looks for a Desktop folder and creates `Desktop/FreeToken/<project>` for projects. This writes outside the XGPT workspace and must be overridden or disabled.
- **Historical note:** `Core/docs/XGPT-GITHUB-RECONCILIATION.md` describes a remote commit `2ccd5a6` containing `providers/freetoken_pool.py` (1,261 lines). That file is **not** in this checkout (`ls` returns "No such file"). The clone here has one commit, so the claim cannot be re-verified from this sandbox. It is recorded as historical; the current plan does not depend on it.

### F-FT-3 — FreeToken is single-process per data directory
- **Status:** VERIFIED. `src/db/lock.ts` claims `<dir>.lock` for the current process and refuses another live holder. XGPT must give FreeToken its own data directory and must never run two FreeToken servers on the same one (the Runtime Manager's single-instance rule).

## 3. Duplicates and obsolete components (candidates, not yet removed)

| Component | Duplicate of | Recommendation |
|---|---|---|
| `Core/android-companion/` | `android/` (both Shizuku + Core health) | merge into one app (decision needed, F-ANDROID-1) |
| `providers/opencode_bridge.py` | OpenCode as an engine | retire after Mission 3 behaviour tests (F-ROUTER-2) |
| `Core/scripts/install-opencode-termux.sh` global `cli.json` write | project-scoped config | stop writing `~/.config/opencode` (F-OC-2) |
| `Installer.py` / `bootstrap-ubuntu.sh` / `bootstrap-termux.sh` / `request.py` | each other | one installer under `scripts/install/` (later milestone) |
| `runtime.py` / `core/runtime_supervisor.py` / `launcher.py` runtime code | each other | consolidate behind one service manager (F-RUNTIME-1) |
| 83 overlapping docs | each other | keep one current doc per topic (F-DOC-1) |
| `providers/unorouter.py`, `pollinations.py`, `deepseek_web.py` | free-provider routing | keep behind the router's policy; they are providers, not gateways |

## 4. Baseline and test evidence

See `docs/audit/TEST_EVIDENCE.md` for command, exit code, and output. Summary:

- Backend baseline (`Core/.venv`, `pytest tests/`): run in the background; result recorded in `TEST_EVIDENCE.md`.
- New preflight unit tests: 14 pass.
- New Persian acceptance tests: 4 pass, 3 strict xfail (defects F-INTENT-2/3/4).
- Real host preflight run: `blocked` (architecture `x86_64`, expected `aarch64`). This is the correct result for this sandbox.
