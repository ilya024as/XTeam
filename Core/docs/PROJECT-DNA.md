# PROJECT DNA — XGPT OS (Phase 0 Discovery)

Date: 2026-12-16 (Asia/Tehran)
Mode: read-only source discovery. No product code, live database, service,
device, or Git state was mutated for this report.

Canonical live repository (live state wins over stale docs):

| Fact | Value |
| --- | --- |
| Root | `/data/data/com.termux/files/home/work/XGPT-audit` |
| Branch / HEAD | `main` / `5d0f9fd` |
| Working tree | 86 changed entries (modified + untracked), preserved as-is |
| Product version in source | `0.3.2` (`Core/xgpt_os/__init__.py`; `android/app/src/main/AndroidManifest.xml:10`) |
| API/dashboard port | `41813` (`Core/xgpt_os/config.py:23`) |
| Database | SQLite, schema `user_version=10` (`Core/xgpt_os/database.py:393`), default `~/.local/share/xgpt-os/xgpt.sqlite3` (`config.py:422`) |
| Android package | `com.xgpt.os`, minSdk 24, targetSdk 34 (`AndroidManifest.xml:15`) |

Note: `AGENTS.md` names `~/XGPT` as canonical. That directory does not exist;
`~/work/XGPT-audit` is the only live repository and is treated as canonical.

## 1. What XGPT is

XGPT OS is a personal, local-first assistant product with three parts:

1. **Core** — a single FastAPI backend (`Core/xgpt_os/app.py: create_app()`)
   exposing ~97 HTTP route decorators across 15 route modules. It owns
   conversations, missions, intent/planning, policy + approval, memory,
   knowledge graph, provider routing, self-healing/self-engineering, and a
   typed device-capability registry backed by an execution gateway.
2. **Frontend** — a single React/Vite dashboard (`Core/frontend`) with 14 views
   (`Core/frontend/src/App.tsx:98-158`): workspace/overview, assistant,
   missions, gateway, capabilities (device), brain (knowledge), engineering,
   terminal, environment, studio, tools, system, project, settings.
3. **Android capsule** — a WebView app (`android/`, package `com.xgpt.os`)
   that ships an embedded CPython 3.14 runtime and the Core package inside
   `assets/runtime.zip`, starts the same `create_app()` server on loopback, and
   renders the same dashboard. It is intended to be a view on the product, not
   a second product.

Plus an **Installer** (`Installer.py`, ~90 KB) that provisions the Python venv,
builds the frontend, writes launchers, and can build/install the APK
(`--install-app`).

## 2. Constitutional design intent (from source + docs)

- **One runtime**: every entry point (`Xgpt` launcher, `python -m xgpt_os`,
  `request.py`, `Core/xgpt_os/server.py`) starts the same Uvicorn app.
  `server.py:14-27` loads `Core/.env` and runs `xgpt_os.app:app`.
- **One mutation path**: user/assistant actions are typed actions executed only
  through `ExecutionGateway` → `PolicyEngine` → `ApprovalManager`
  (`core/gateway.py:55 UnifiedGateway`; `core/orchestrator.py` is the typed
  decision facade; `core/missions.py` executes mission steps).
- **One database**: SQLite at `data_dir/xgpt.sqlite3`; `config.py` owns path
  derivation; `workspace_dir` is `data_dir/shell-workspace` (`config.py:266-274`).
- **One model routing layer**: `providers/` (catalog, discovery, router,
  health, cooldowns, credentials, opencode_bridge, deepseek_web, free_tier,
  openai_compatible, unorouter, user_providers).
- **Security boundaries** (`Core/docs/XGPT-SECURITY-INVARIANTS.md`, I1–I12):
  session cookie + CSRF + trusted device + one-time handoff token
  (`Core/xgpt_os/security.py`, `api/routes/auth.py`); pairing required for
  normal browser sessions; pairing/handoff/approval/audit are never bypassed.
- **Evidence rule**: model prose is not evidence; only Core probe results set
  `verified=True` (`core/orchestrator.py` docstring).

## 3. Runtime surfaces and ownership (as implemented today)

| Surface | Owner | Ports | Data root |
| --- | --- | --- | --- |
| Termux / Linux host runtime | Owner's shell / runit / `Xgpt` launcher | 41813 | `$HOME/.local/share/xgpt-os` |
| APK `auto` mode | Adopts an existing healthy runtime on 41813 if found | 41813 | Termux's data root (same DB/workspace as host) |
| APK `bundled` mode | APK's own child process (`RuntimeInstaller.java`) | 41814 → 41815 fallback | App-private `XGPT_DATA_DIR` (`files/.../.local/share/xgpt-os`) |

Evidence:

- `android/app/src/main/java/com/xgpt/os/RuntimeInstaller.java:51,62` —
  `FALLBACK_PORTS = {41814, 41815}`, `CANONICAL_PORT = 41813`.
- `RuntimeInstaller.java:341-364` — sets `HOME`, `TMPDIR`,
  `XGPT_DATA_DIR=home/.local/share/xgpt-os`, `XGPT_HANDOFF_FILE`,
  `STANDALONE_PORT`, `PYTHONHOME/PATH/LD_LIBRARY_PATH`, `XGPT_CAPSULE=1`, and
  optionally `XGPT_ENABLE_SHELL_EXEC=1` when the owner toggled
  `advanced_shizuku`.
- `runtime.zip → app/standalone.py` — reads `STANDALONE_PORT` (default 41813),
  builds `Settings.from_env()` with that port, seeds
  `shell-workspace` from `app/project.tar.gz` once, issues a one-time handoff
  token, then runs `create_app()` + Uvicorn on `127.0.0.1`.
- `MainActivity.java` — mode selection (`auto` / `bundled` / `external`)
  around lines 1208-1260; starts/stops `XgptRuntimeService` around
  lines 450-463; lifecycle hooks at lines 1353-1461.
- `XgptRuntimeService.java:78-83` — foreground service returns
  `START_NOT_STICKY`; it only holds foreground importance for the child.

**Hard truth about current runtime independence:** the capsule does own an
embedded Python runtime and can run bundled without Termux, but it is **not**
yet a fully independent lifecycle owner:

- No boot receiver, no watchdog/AlarmManager/WorkManager restart, no
  `START_STICKY` recovery; `XgptRuntimeService` never supervises or restarts the
  Python child.
- `onStop`/`onDestroy` in `MainActivity` stop the runtime child and foreground
  service; background survival depends on the Activity/FGS staying alive.
- `RuntimeInstaller` extracts into app-private storage and relies on either
  `libxgptpython.so` + `/system/bin/linker64` (native lib path from
  `nativeLibraryDir`) or extracted interpreter execution; exec-from-writable-
  data restrictions on targetSdk ≥29 are why the linker route exists.
- `runtime.zip` in assets is stale: mtime 2026-12-13 00:26 (33 MB, 3087
  entries) while backend/frontend source changed through 2026-12-16. The
  newest APK output is `XGPT-OS-0.3.1-107-...-5d0f9fd-debug.apk` (2026-12-15
  22:03) while source manifest now declares `versionCode=108`,
  `versionName=0.3.2`. Artifacts do not represent current source.

## 4. Split-brain and duplication findings

1. **Two data roots in one product.** `auto` mode adopts the host runtime at
   41813 (Termux data dir); `bundled` mode creates an app-private data dir and
   its own SQLite DB + workspace. Same dashboard, different histories,
   providers, approvals, memories. This contradicts "one canonical workspace,
   one runtime, one DB" and can confuse the owner about which state is real.
2. **Two runtime owners.** Termux (`Xgpt`/runit) and the APK child process are
   independent supervisors of the same code with different ports, data and
   lifecycle. `runtime.py:843` already special-cases `standalone.py` /
   `XGPT_CAPSULE=1` in process detection, but there is no single ownership
   contract (which one is allowed to start/stop/upgrade what).
3. **Stale docs vs code.** `android/README.md` (and older audit docs) claim
   stricter lifecycle/crash-recovery and port behavior than the Java code
   implements (e.g. "never restarts in a loop" vs no supervisor/recovery at
   all; capability counts in older notes vs 21 registered capability IDs).
4. **Duplicate planning docs.** `Core/docs` contains many overlapping
   historical reports (`XGPT-TARGET-ARCHITECTURE.md`,
   `XGPT-FINAL-ARCHITECTURE.md`, `XGPT-ARCHITECTURE-GAP-REPORT.md`, etc.).
   This Phase 0 set is additive and does not overwrite them; the debt report
   lists this for later consolidation.

## 5. Pre-existing work and safety baseline

- No commit/push, no git clean/reset/checkout, no live DB writes, no device or
  Shizuku mutation were performed.
- Current uncommitted tree includes prior stabilization changes to backend
  (`app.py`, `config.py`, routes `models.py`, `permissions.py`, `shell.py`,
  `system.py`, core `diagnostics.py`, `intent.py`, `dashboard_health.py`,
  `self_engineering.py`, provider/security modules) and frontend
  (`App.tsx`, panels, `api.ts`, styles, tests, `package.json`). These are
  preserved and not part of this discovery diff.
- Recorded prior-batch evidence (not re-run in this read-only pass; see
  `Core/docs/XGPT-VERIFICATION-LOG.md`): backend targeted pytest 153 passed,
  pyflakes/py_compile RC=0; frontend 219/219 tests, `tsc -b`/eslint/build
  RC=0; isolated mirror human chat flow 18/18 PASS; provider status
  reconciliation 7/7 with 0 mismatches.

## 6. Risk-ranked discovery conclusions (input to phased plan)

| # | Risk | Severity | Why it comes first |
| --- | --- | --- | --- |
| R1 | Two data roots / two runtime owners (split-brain) | Critical | Silent data divergence and duplicate serving risk; violates constitution |
| R2 | APK has no real lifecycle owner (no boot/crash recovery/watchdog; stops with UI) | Critical | "Independent APK product" is not true outside foregrounded use |
| R3 | Built artifacts stale vs source (`runtime.zip` Dec 13, APK 0.3.1/107 vs source 0.3.2/108) | High | Any device test would validate old code; release traceability broken |
| R4 | Android platform risk: targetSdk 34 vs current Play requirement (API 36 era), phantom-process limits, Doze/battery restrictions | High | Affects install on new devices and background reliability |
| R5 | Security surface of WebView + JS bridges + handoff token + advanced Shizuku/shell env | High | Must prove no auth/CSRF/approval/secret regression before widening capability |
| R6 | Docs/registry drift (README + multiple conflicting architecture docs) | Medium | Misleads future work and verification claims |
| R7 | God-file / large module convergence debt (`MainActivity.java` 1158 lines, `app.py` 741, `runtime.py` 947, `security.py` 1093, `update_engine.py` 1126, `device/terminal_intel.py` 1065) | Medium | Slows safe change and raises regression risk |
| R8 | Test gap for Android runtime/lifecycle/device scenarios (no on-device or Robolectric evidence for recovery/ports/upgrade) | Medium | Cannot mark runtime independence VERIFIED without it |

## 7. Approval gate

Architecture and the phased plan are presented for owner approval. Until
explicit approval: no code edits, no restart/deploy of live `:41813`, no APK
build/install, no DB touch, no commit/push.

## 8. N.33 production hardening addendum (2026-12-17)

This addendum updates the Phase 0 discovery snapshot without deleting it. The
single-runtime / single-database / single-routing / single-execution-path
architecture is preserved; N.33 hardens the existing Core rather than adding a
parallel system.

- **Least-privilege delegation (Phase 1):** `opencode.delegate` accepts only
  validated permissions (`read`, `edit`, `test`, `shell`, `install_packages`,
  `git_push`), generates an isolated OpenCode `permissions` ruleset, whitelists
  the child environment, enforces CPU/file-size/output/time limits, runs in a
  new process group and kills the process tree on cancellation or timeout.
  Live isolated OpenCode proof (mock OpenAI-compatible route, `read/edit/test`
  only): `read`/`edit` allowed, `python -m pytest` allowed by `test`, while
  `.env` read/edit, shell access, `git push`, `pip install` and external
  directory reads were rejected with `permission.rejected`.
- **Model gateway truth (Phase 2):** `providers/router.py` enforces
  tool-capable route selection for operational work, context-window fit,
  bounded retries with jitter (max 5 attempts), fallback only on recoverable
  errors, and records selected vs actual model plus fallback reason. Live
  LiteLLM checks: `/v1/models` 200 (28 IDs), `/v1/model/info` 200 (29 entries),
  `/v1/chat/completions` 200 for `groq-oss-20b`; Core router → LiteLLM streaming
  route returned `OK` with `selected_model_id=actual_model_id=groq-oss-20b`.
  External gateway finding: `pollinations-free` currently points at a stale
  upstream `openai/gpt-6-luna:classic` and returns HTTP 400; it is reported as
  degraded, not hidden. No provider keys are written to code, logs, or UI.
- **Lifecycle and recovery (Phases 3–4):** `MissionManager` records durable
  lifecycle stages (`inspect → plan → approval → execute → diff → test → verify
  → complete`), captures a per-mission baseline before mutating tools, emits
  real change/test/verification events, allows one bounded self-correction
  retry, and rolls back unsuccessful changes (only mission-changed files,
  preserving pre-existing dirty files and secrets). Startup marks abandoned
  `running/queued/classifying/verifying` missions as `interrupted`; shutdown
  cancels delegated process groups and live mission tasks.
- **Clone scenarios (Phase 5):** real temp-clone pytest verification proves
  regression detection and rollback; mid-stream provider disconnect falls back
  with `network` evidence; HTTP 429 TPM limit falls back with `rate_limited` and
  Retry-After evidence; cancellation marks missions `cancelled`; timeout kills
  the OpenCode child process; abrupt stop baseline recovery and restart
  interruption are covered by `Core/tests/test_n33_scenarios.py`.
- **Backend-backed UI (Phase 6):** `GET /api/v1/missions/{id}/telemetry`
  aggregates durable `mission_events`, pending approval, router health/free
  tier, tests, changes, rollback and runtime health; the frontend
  `MissionTelemetryPanel` renders only this payload (no invented state) in a
  Persian RTL mobile-first Pro Glass layout inside the existing 14 views.
- **Evidence boundary:** tests use temp databases/projects only; the live DB,
  signed APK and canonical dirty tree were not mutated or committed. No Android
  source changed in N.33, so the existing signed APK was left untouched and no
  new APK build is claimed. Device install and Android 16 manual E2E remain
  unverified; live service deploy/restart and commit/push await explicit owner
  approval.
