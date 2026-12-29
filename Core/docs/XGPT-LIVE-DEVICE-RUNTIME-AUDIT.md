# XGPT — Live Device & Real Runtime Evidence Audit

Date: 2026-12-15 (local device timezone +03:30)
Repository root: `/data/data/com.termux/files/home/work/XGPT-audit`
Base revision at audit start: `0edb829` (`main`), working tree clean before changes.
Method: read-only live commands on the device and live HTTP probes; no live DB
writes, no device mutations, no provider calls beyond what the running runtime
itself already makes; isolated pytest runs use temporary databases only.
Status labels used: `INSTALLED`, `EXECUTABLE`, `RUNTIME VERIFIED`,
`UNIT/ISOLATED VERIFIED`, `UNVERIFIED`, `BLOCKED`.

---

## A. Live environment discovery

Each tool is recorded with three independent facts: installed (binary/file
exists), executable (invoked successfully), successfully verified (produced a
real, observed result for its intended purpose).

| Tool | Installed | Executable | Successfully Verified |
|---|---|---|---|
| Termux Shell | `/data/data/com.termux/files/usr/bin/zsh` | `id`, `pwd`, `uname` ran | **RUNTIME VERIFIED** — uid `u0_a329`, `aarch64 Android`, `TERMUX_VERSION=0.118.3` |
| Termux:API | 60+ `termux-*` binaries in `$PREFIX/bin`, `com.termux.api` process running | `termux-battery-status` ran | **RUNTIME VERIFIED (battery)** — JSON: 21%, charging, HEALTH GOOD. Notification/clipboard not accessed (privacy) |
| Android SDK / ADB | `adb` at `$PREFIX/bin/adb` | `adb version` → 1.0.41 / 37.0.0p1-android-tools | **EXECUTABLE ONLY** — `adb devices` listed no attached/authorized devices; no device-side ADB capability proven |
| Shizuku / rish | `rish` + `rish_shizuku.dex` in `$PREFIX/bin`; `com.termux.api` present, **no Shizuku process** | `rish -c 'id'` exits with message requiring `RISH_APPLICATION_ID` | **NOT VERIFIED / BLOCKED** — wrapper line 24 still defaults to placeholder `"PKG"`; Shizuku service not connected |
| Python (Termux) | `$PREFIX/bin/python3` | `python3 --version` → Python 3.14.10 | **RUNTIME VERIFIED** (used for read-only DB/JSON probes) |
| Git | `$PREFIX/bin/git` | `git --version` → 2.56.1 | **RUNTIME VERIFIED** (`git status`, `git diff --check`) |
| Node.js / npm | `$PREFIX/bin/node`, `$PREFIX/bin/npm` | Node `v26.14.0`, npm `12.2.2` | **RUNTIME VERIFIED** (plugin tests executed under Node) |
| Local XGPT backend | pid `28217`, `.../Core/.venv/bin/python -m xgpt_os serve` | responds on `127.0.0.1:41813` | **RUNTIME VERIFIED** — `/api/v1/health` HTTP 200, `status: ok`, commit `0edb829…`, uptime ~3510 s |
| Existing runtime | pid `28217`, ppid `1`, cwd `Core`, `XGPT_ENV=production`, `XGPT_PORT=41813` | live HTTP + `/proc` inspection | **RUNTIME VERIFIED** (with supervisor mismatch recorded below) |
| Existing PTY | `PtySessionManager` routes present; `/dev/pts` not listable from app uid | `tests/test_terminal_sessions.py` creates real shell PTY sessions in an isolated app | **UNIT/ISOLATED VERIFIED** — 12/12 tests pass against real PTY; live product PTY not opened (would create a session row in the live DB / needs auth) |
| Diagnostic endpoints | FastAPI route table in `Core/xgpt_os/api/routes/` | `/api/v1/health` 200; `/api/v1/runtime`, `/api/v1/capabilities`, `/api/v1/environment` require session (401 without cookie) | **RUNTIME VERIFIED** (public health + auth boundary); protected endpoints not called live without an owner session |
| Linux userspace (proot-distro) | `proot-distro`, containers `debian` and `ubuntu` listed | `proot-distro login debian -- /usr/bin/python3 --version` → **Python 3.13.5**, `DEBIAN_OK`, `DEBIAN_VERSION 13.8`, rootfs 614 MB | **RUNTIME VERIFIED independently of XGPT** — not proof that XGPT's action path executed it in-process |
| OpenCode (port 52031) | pid `9982` `opencode serve --service`, pid `26766` TUI | HTTP 200 on `127.0.0.1:52031/` | **RUNTIME VERIFIED** (see also plugin tests: HUD 39/39, live-models 25/25) |

---

## B. Real device diagnostics (read-only)

| Item | Observed value | Evidence |
|---|---|---|
| Android version | Android 17 (API level 37) | `getprop ro.build.version.release` / `ro.build.version.sdk` |
| Device architecture | `arm64-v8a`, kernel `6.6.118-android15-8-g0908354dac1b-ab16143355-4k`, aarch64 | `getprop ro.product.cpu.abi`, `uname -a` |
| Device model | `2412DPC0AG` | `getprop ro.product.model` |
| Storage | 479 GB total, 103 GB used, **376 GB available (22% used)** on `/data/user/0` | `df -h "$HOME"` |
| Memory | MemTotal 11,583,644 kB; **MemAvailable 3,795,372 kB**; swap 12,582,908 kB total / 7,241,104 kB free | `/proc/meminfo` |
| CPU | 4 cores | `nproc` |
| Battery | 21%, `CHARGING`, `PLUGGED_AC`, temp 36.7 °C, voltage 3835 mV, health GOOD, cycle 582 | `termux-battery-status` (RC 0) |
| Network | Loopback `127.0.0.1`, Wi-Fi `10.245.142.229/24`, plus two additional interface addresses; default route readable | `ip -o addr show`; no traffic/content captured |
| Termux | `TERMUX_VERSION=0.118.3`, `PREFIX=$HOME/../usr`, `com.termux` process pid 24905 | env + `ps` |
| Termux:API | `com.termux.api` process pid 19725; battery API functional | `ps`, `termux-battery-status` |
| Shizuku | No Shizuku process/socket observed; `rish` fails with `RISH_APPLICATION_ID` requirement | `ps`, `rish -c 'id'` |
| Shell processes | `faterm -- zsh -i` (pid 28082 → 28124), `runsvdir` pid 24937, watchdog sh pid 24949 (all pre-existing) | `ps` |
| XGPT backend process | pid 28217, `python -m xgpt_os serve`, cwd `Core`, env `XGPT_HOST=127.0.0.1`, `XGPT_PORT=41813`, `XGPT_ENABLE_TERMUX_ACTIONS=0`, `XGPT_BUILD_COMMIT=0edb829…` | `/proc/28217/cmdline`, `/proc/28217/environ`, health |
| Runtime directories | `~/.local/share/xgpt-os` exists (private 0700); `environment/install-state.json` state `COMPLETED` distro debian, returncode 0; `agent-memory/`, `qa/` present | `ls -la`, file read |
| Linux binaries / toolchain | `proot-distro`, `clang 21.1.8`, `gcc`, `make`, `cmake` on PATH; Debian 13.8 trixie rootfs installed (614 MB), Python 3.13.5 inside | `command -v`, `proot-distro list/login` |
| Python / Node / Git versions | Python 3.14.10 (Termux), Node v26.14.0, npm 12.2.2, Git 2.56.1 | direct version commands |

No notifications, clipboard, personal files, location, contacts, or other private
content were read.

---

## C. Real execution paths traced

### C1. Chat / model completion
`core/frontend` UI (`createMission`, `api.ts`)
→ `POST /api/v1/missions` (`Core/xgpt_os/api/routes/missions.py:35`, session + CSRF required)
→ mission orchestrator (`Core/xgpt_os/core/missions.py`, runs gateway request)
→ `ModelRouter` (`Core/xgpt_os/providers/router.py`) chooses a verified route
→ provider adapter (`OpenAICompatibleProvider` or `OpenCodeBridgeProvider`)
→ **real subprocess**: `OpenCodeBridgeProvider.complete()` runs
`opencode run --standalone --archived --agent plan --format json --model opencode/<model> …`
→ JSON event stream parsed by `extract_text()`
→ mission events / messages returned to UI.
**Live evidence:** while the audit ran, pid `28217` (XGPT) was observed spawning
pid `5717` (`opencode run --standalone --archived --agent plan …`) which spawned
pid `5743` (`opencode serve --stdio --port 0`). Notification/test state was not
touched. The provider policy-block failure path is the Blocker fixed in section G.

### C2. Interactive PTY terminal
`PtyTerminal.tsx` / `api.ts` (`streamShellSession`)
→ `POST /api/v1/shell/sessions`, `.../input`, `.../resize`, `GET .../stream` (SSE)
→ `ShellService` + `PtySessionManager` (`Core/xgpt_os/device/pty_sessions.py`)
→ **real PTY child process** (shell) with scrubbed env
→ output buffer + exit code streamed via SSE.
**Evidence:** isolated integration suite `tests/test_terminal_sessions.py` (12 tests)
passed with real shell sessions, streaming, Ctrl-C, real exit codes, resize,
reconnect cursor semantics, session limits, and auth/CSRF checks. Live product
sessions were not created to avoid mutating the live DB.

### C3. Device / Termux actions
`PermissionCenter` / assistant action
→ `POST /api/v1/permissions/actions/{action_id}/execute` (or tool call via mission)
→ `UnifiedGateway.execute*` (`Core/xgpt_os/core/gateway.py`)
→ `ExecutionGateway` policy + ApprovalManager + permission gate
→ typed `ActionSpec` handler
→ `TermuxAPIAdapter` invokes `termux-*` binary
→ real process output returned.
**Live status:** `register_termux_actions` is only active when
`XGPT_ENABLE_TERMUX_ACTIONS=1`; the live runtime env explicitly has
`XGPT_ENABLE_TERMUX_ACTIONS=0`, so no Termux mutating action is registered in the
live process. This is the documented security boundary, not a bypass.

### C4. Shizuku-dependent operations
`device/shizuku.py` → `rish` wrapper → `app_process … ShizukuShellLoader`
→ Shizuku privileged service.
**Live status:** **BLOCKED / not implemented in this environment** — no Shizuku
service process, `rish` wrapper still has placeholder package id and refuses to
run. Related capability checks in the prior device audit failed accordingly.

### C5. Independent Linux userspace (proot-distro)
`EnvironmentPanel` → `GET /api/v1/environment` (session required)
→ `EnvironmentManager.status()` detects host/rootfs/installed distros
→ install/exec actions are gateway-gated (`environment.install`, `environment.exec`)
→ `proot-distro login <distro> -- <argv>` via `subprocess.run`.
**Live evidence:** the same command executed manually on the device:
`proot-distro login debian -- /bin/sh -c 'echo DEBIAN_OK; cat /etc/debian_version; uname -m; id -u'`
returned `DEBIAN_OK`, `13.8`, `aarch64`, `0` (RC 0). The product HTTP route
itself was not invoked live because it requires an owner session.

### C6. Platform health / runtime identity
`SystemPanel` → `GET /api/v1/health` (public)
→ `Core/xgpt_os/api/routes/system.py:33 health()`
→ `database.health()` + `detect_service()` snapshot
→ JSON returned.
**Observed live:** HTTP 200, `status: ok`, `pid: 28217`, `uptime ~3510 s`,
`mode: daemon`, `supervisor: {manager: runit, name: xgpt, state: stopped}` while
`sv status xgpt` says `down: xgpt: 0s, normally up, want up` even though pid
28217 is serving. See Finding 2.

### C7. Environment / capability diagnostics
`GET /api/v1/environment`, `GET /api/v1/capabilities`, `GET /api/v1/runtime`
exist in the app route table and are protected by `require_session`; without a
session each returned `HTTP 401`. Their live authenticated payloads were not
collected in this audit (no owner session; pairing would write a session row to
the live DB, which the audit rules forbid).

---

## D. Live runtime proof (non-destructive commands)

| Check | Command | Observed output | Verdict |
|---|---|---|---|
| Shell identity | `id; pwd; echo $SHELL` | `uid=10329(u0_a329)…`; repo path; `/…/zsh` | RUNTIME VERIFIED |
| Working directory | `pwd` (repo root) | `/data/data/com.termux/files/home/work/XGPT-audit` | RUNTIME VERIFIED |
| Python execution | `python3 --version` | `Python 3.14.10` | RUNTIME VERIFIED |
| Debian Python | `proot-distro login debian -- /usr/bin/python3 --version` | `Python 3.13.5` | RUNTIME VERIFIED (real Debian rootfs, not Termux Python) |
| Git | `git --version; git status --short; git diff --check` | `git version 2.56.1`; clean before edits; `DIFF_CHECK_RC=0` | RUNTIME VERIFIED |
| Process listing | `ps -eo pid,ppid,etime,comm,args` | XGPT pid 28217, OpenCode pid 9982/26766, children 5717/5743, runsvdir 24937, watchdog 24949 | RUNTIME VERIFIED |
| Runtime filesystem | `ls -la ~/.local/share/xgpt-os` | private dirs, `environment/install-state.json` readable | RUNTIME VERIFIED |
| Backend health | `curl -sS http://127.0.0.1:41813/api/v1/health` | HTTP 200, `{"service":"xgpt-os","status":"ok",…}` | RUNTIME VERIFIED |
| API response / auth boundary | `curl … /api/v1/environment` | `{"detail":"Authentication required"}` HTTP 401 | RUNTIME VERIFIED |
| Session PTY + reconnect | `pytest tests/test_terminal_sessions.py -q` | `............ [100%]` 12 passed | ISOLATED VERIFIED (real PTY) |
| Runtime routes / watchdog | `pytest tests/test_single_runtime_identity.py tests/test_runtime_routes.py tests/test_watchdog.py -q` | 22 passed, 8 passed | ISOLATED VERIFIED |
| OpenCode web | `curl -o /dev/null -w '%{http_code}' http://127.0.0.1:52031/` | HTTP 200 | RUNTIME VERIFIED |

Note: the pytest pipeline used zsh, so `$PIPESTATUS` printed empty; the pytest
output itself showed `100%` with no failures and exit status from the foreground
test command was observed as zero. Exact test counts are listed above.

---

## E. UI evidence

- No browser automation, Playwright, Chromium, scrcpy, or UI screenshot tool is
  available in this environment (`command -v` returned MISSING for all).
  `screencap` exists only as `/system/bin/screencap`; no screenshot was taken
  because it requires permissions and owner confirmation, and the owner's
  previously referenced screenshots are not present in this session context.
- **Live visual observation of the UI is therefore UNVERIFIED.** No claim is
  made about rendered appearance, first-launch flow, or touch behavior from
  this audit.
- Static/runtime checks actually available:
  - `GET /` on 41813 returns the RTL Persian shell HTML (`<html lang="fa" dir="rtl">`,
    viewport meta) HTTP 200, 902 bytes.
  - `GET /` on 52031 returns HTTP 200, 9154 bytes (OpenCode compiled dashboard).
  - The prior N.26 CSS cascade guard and 213/213 frontend gate remain the last
    frontend seal (`qa/frontend-gate11.log`); backend changes in this audit do
    not touch frontend assets.
- Items from E that remain **UNVERIFIED live**: navigation, mobile
  responsiveness, empty/loading states, duplicate sections, broken controls,
  runtime status consistency in the rendered DOM, first-launch flow.

---

## F. Findings (evidence-based engineering format)

### Finding 1 — BLOCKER: OpenCode bridge misclassifies provider security-policy denial as retryable generic error
- **Evidence:** Live OpenCode log has `AI.Error: Access denied by security policy.`; the running XGPT process uses the bridge (`opencode run` pid 5717 child of pid 28217). Reproduction against the unmodified code: `_classify_failure("AI.Error: Access denied by security policy.")` returned `('bridge_error', True, None)`. The HTTP adapter already classifies the same message as `policy_blocked` (`Core/xgpt_os/providers/openai_compatible.py:241-245`), but `opencode_bridge.py` had no matching branch.
- **Command or API:** `.venv/bin/python -c "from xgpt_os.providers.opencode_bridge import _classify_failure; print(_classify_failure('AI.Error: Access denied by security policy.'))"`; live log `~/.local/share/opencode/log/opencode.log`.
- **Observed output:** `('bridge_error', True, None)`; gateway retry loop retries `retryable=True` routes up to `XGPT_PROVIDER_MAX_ATTEMPTS=3`, and `_safe_failure_message` fell through to the generic Persian "پاسخ معتبر از مدل دریافت نشد…".
- **Source File:** `Core/xgpt_os/providers/opencode_bridge.py` (`_classify_failure`, `complete` failure message map), `Core/xgpt_os/providers/router.py` (`_safe_failure_message`).
- **Root Cause:** The CLI-bridge error classifier was not updated when policy/region block classification was added to the HTTP provider.
- **Impact:** Every free-bridge request denied by provider policy wastes up to two extra subprocess starts and backoff sleeps (each `opencode run` spawns OpenCode, observed pid 5717/5743), and the owner sees an unclear generic failure instead of the real actionable cause. This is the same failure the owner hit in the TUI.
- **Proposed Fix / Implemented:** Map security-policy denial to non-retryable `kind="policy_blocked"`, map it to a clean message without echoing raw stderr, and add Persian actionable messages for `policy_blocked` and `region_blocked` in `_safe_failure_message`.
- **Regression Test:** `tests/test_opencode_bridge.py::test_bridge_security_policy_denial_is_not_retried_and_hides_raw_output`; `tests/test_gateway.py::test_policy_block_is_not_retried_and_has_an_actionable_persian_message` (asserts single call, Persian message, no raw text echo).
- **Verification Status:** `UNIT/ISOLATED VERIFIED` — targeted pytest `test_opencode_bridge.py` + `test_gateway.py` → 66 passed, RC 0; `pyflakes` RC 0; live running pid 28217 still runs pre-fix code until an approved clean restart, so live runtime effect is `UNVERIFIED` until restart.

### Finding 2 — Health endpoint reports supervisor `stopped` while the runtime is alive
- **Evidence:** `curl /api/v1/health` returned pid 28217 `status: ok`, `mode: daemon`, `supervisor.state: stopped`; `sv status xgpt` returned `down: xgpt: 0s, normally up, want up`; pid 28217 has ppid 1 and was not spawned by runsv (runsv xgpt pid 24939 has no child; run script not active).
- **Command or API:** `curl -sS http://127.0.0.1:41813/api/v1/health`; `sv status xgpt`; `ps -eo pid,ppid,args | grep runsv`.
- **Observed output:** health JSON `{"pid":28217,...,"mode":"daemon","supervisor":{"manager":"runit","name":"xgpt","state":"stopped"}}`; `sv status` shows down while HTTP 200 responds.
- **Source File:** `Core/xgpt_os/api/routes/system.py` (`health` returns raw `service.state`), `Core/xgpt_os/runtime.py` (`detect_service`, `runtime_mode_for_self`).
- **Root Cause:** Runtime was started outside runit (out-of-band daemon), while health reports runit's view without reconciling "supervisor says stopped but self PID is healthy". `runtime_mode_for_self` only calls it daemon if PID file matches; the live process reports daemon likely from the PID file written at startup, while runit's service is down.
- **Impact:** Dashboard/system/CLI checks can show contradictory service state; an owner-initiated `sv`-based lifecycle action may behave unexpectedly relative to the currently running daemon. Not a data-loss or security issue, but a runtime-truth inconsistency.
- **Proposed Fix:** Reconcile in `health()`/`detect_runtime`: when live health PID is alive and supervisor state is `stopped`, expose `mode: external`/warning (or launch through runit consistently) instead of raw `stopped`; add a regression test for "alive API + supervisor stopped". Needs careful review of lifecycle/restart semantics before changing.
- **Regression Test:** Proposed: `tests/test_runtime.py` / `tests/test_single_runtime_identity.py` case with fake supervisor `stopped` + live health PID.
- **Verification Status:** `DIAGNOSED (live observed)`; not fixed in this batch (deferred as higher-risk lifecycle change).

### Finding 3 — Shizuku/`rish` is installed but unusable on this device
- **Evidence:** `rish` at `$PREFIX/bin/rish` contains `export RISH_APPLICATION_ID="PKG"` placeholder and is not executable into a working shell; `rish -c 'id'` printed the `RISH_APPLICATION_ID` error; `ps` shows no Shizuku process; prior device audit recorded Shizuku connection failures.
- **Command or API:** `sed -n '1,30p' $PREFIX/bin/rish`; `timeout 12 rish -c 'id'`; `ps -eo pid,args | grep -i shizuku`.
- **Observed output:** `RISH_APPLICATION_ID is not set, set this environment variable to the id of current application (package name)`; no Shizuku process.
- **Source File:** device environment (`$PREFIX/bin/rish`), `Core/xgpt_os/device/shizuku.py`.
- **Root Cause:** Shizuku app is not running/granted and the bundled `rish` wrapper was not configured with `com.termux`; the wrapper itself ships from Termux packaging with `PKG` placeholder.
- **Impact:** Every Shizuku-dependent capability check/action is blocked (privileged device automation cannot work).
- **Proposed Fix:** Owner action: install/open Shizuku, authorize wireless debugging, grant Termux, copy `rish` to app-private directory and set `RISH_APPLICATION_ID=com.termux` (or export it). No automatic modification of device/Shizuku state made.
- **Regression Test:** `tests/test_shizuku.py` covers adapter logic; live check requires device setup; cannot be verified from repo tests.
- **Verification Status:** `BLOCKED (owner/device action required)`.

### Finding 4 — `/openapi.json` (and `/docs`) return the SPA HTML with HTTP 200
- **Evidence:** `curl -o /dev/null -w '%{http_code} %{content_type} %{size_download}' http://127.0.0.1:41813/openapi.json` → `200 text/html; charset=utf-8 902`; body begins with the dashboard `<html lang="fa" dir="rtl">…`. `/api/v1/nope` correctly returns `404 application/json`.
- **Command or API:** `curl -sS http://127.0.0.1:41813/openapi.json`.
- **Observed output:** HTTP 200 HTML (902 bytes) instead of OpenAPI JSON schema.
- **Source File:** SPA catch-all fallback in `Core/xgpt_os/app.py` (serving `frontend/dist/index.html` for non-API paths); not verified line-by-line yet.
- **Root Cause:** The frontend history-fallback route matches `/openapi.json` and `/docs` before/without a 404 exclusion, or FastAPI docs are disabled while fallback serves index.
- **Impact:** Tooling/automation that fetches `/openapi.json` gets HTML that fails JSON parsing (observed directly in this audit); diagnostic schema discovery is misleading. API routes themselves are unaffected.
- **Proposed Fix:** Exclude `/openapi.json`, `/docs`, `/redoc` from SPA fallback (return FastAPI docs/schema or explicit 404 JSON); add route-level test.
- **Regression Test:** Proposed `tests/test_ui_audit.py` or app route test asserting `/openapi.json` is JSON (or 404) not HTML.
- **Verification Status:** `DIAGNOSED (live observed)`; not fixed in this batch (not a blocker; keep scope small).

### Finding 5 — Device mutation actions are intentionally unregistered in the live runtime
- **Evidence:** Live process environment `/proc/28217/environ` contains `XGPT_ENABLE_TERMUX_ACTIONS=0`; `Core/xgpt_os/device/actions.py` states Termux actions register only with that flag; live tests for device actions run in isolated configs.
- **Command or API:** `tr '\0' '\n' < /proc/28217/environ | grep XGPT_ENABLE_TERMUX_ACTIONS`; source `actions.py:117-130`.
- **Observed output:** `XGPT_ENABLE_TERMUX_ACTIONS=0`.
- **Source File:** `Core/xgpt_os/device/actions.py`, `Core/xgpt_os/app.py`.
- **Root Cause:** Conservative default-zero-action security boundary; the owner has not enabled device mutation actions for the live service.
- **Impact:** XGPT can inspect environment/capabilities but cannot execute Termux:API actions (toast, notification, torch, etc.) in the live runtime even with approval; assistant "do it" flows that need these actions will be limited to non-device work.
- **Proposed Fix:** Product decision for owner: explicitly enable `XGPT_ENABLE_TERMUX_ACTIONS=1` only if desired, with approval policy unchanged; no change made autonomously because this is a security boundary.
- **Regression Test:** Existing `tests/test_device_security_invariants.py` and action tests pin default-off behavior.
- **Verification Status:** `RUNTIME OBSERVED, BY DESIGN (owner decision pending)`.

---

## G. First execution rule — prioritized work and completed repair

Priority order (user value × security × dependency × cost):
1. **P0 / Blocker — OpenCode bridge policy-block misclassification** (Finding 1): directly affects the primary free-model path the owner is using and caused the observed error; lowest-risk, isolated code fix.
2. P1 — Shizuku/rish blocker (Finding 3): blocks all privileged device automation; requires owner/device action.
3. P1 — Live supervisor truth inconsistency (Finding 2): lifecycle reliability; needs careful runtime semantics review.
4. P2 — `/openapi.json` HTML fallback (Finding 4): tooling correctness.
5. P2 — Termux actions disabled (Finding 5): explicit owner security decision, by design.

Selected lowest-risk real fix: **Finding 1** — 4-file diff:
- `Core/xgpt_os/providers/opencode_bridge.py`: classify policy denial as non-retryable `policy_blocked`; dedicated message; raw stderr not echoed.
- `Core/xgpt_os/providers/router.py`: Persian actionable safe messages for `policy_blocked` and `region_blocked`.
- `Core/tests/test_opencode_bridge.py`, `Core/tests/test_gateway.py`: regression tests.

Tests run:
- `Core/.venv/bin/python -m pytest tests/test_opencode_bridge.py tests/test_gateway.py -q` → **66 passed**, RC 0.
- `Core/.venv/bin/python -m pytest tests/test_free_tier_router.py tests/test_provider_discovery.py tests/test_opencode_status.py tests/test_provider_cooldowns.py -q` → **22 passed**, RC 0.
- `Core/.venv/bin/python -m pytest tests/test_terminal_sessions.py tests/test_watchdog.py tests/test_single_runtime_identity.py tests/test_runtime_routes.py -q` → **12 + 8 + 22 passed** (separate invocations), no failures.
- `Core/.venv/bin/python -m pyflakes …changed files` → RC 0.
- `git diff --check` → RC 0.

Not run / limits:
- Full backend suite not re-run in this batch (last full seal remains `FULL_RC=0`, 1091 passed on earlier revision); change is limited to provider error classification + safe message + tests.
- Live process pid 28217 has not been restarted, so the fixed classification is not yet active in the live runtime; no restart performed without owner approval.
- No commit or push performed (requires explicit owner approval per Mission 14 boundary).
- Earlier Mission 15 (`Core/docs/XGPT-AUTONOMOUS-BRAIN-REPORT.md`, sections A–O) still pending; not claimed complete here.

---

## Appendix — raw evidence locations
- Live health / sv / processes / device commands: captured in this session transcript (2026-12-15 ~17:47–18:12 local).
- OpenCode log: `~/.local/share/opencode/log/opencode.log` (`AI.Error: Access denied by security policy.`).
- Changed code diff: `git diff` in `/data/data/com.termux/files/home/work/XGPT-audit` (uncommitted, 4 files, +61 lines).
- Last sealed gates: `~/.local/share/xgpt-os/qa/frontend-gate11.log`, `qa/pytest-full-rerun19.log` (pre-existing seals, not generated by this audit).

---

## Addendum — 2026-12-15 18:07–18:12 (+03:30) live re-verification after clean restart

The owner/operator restarted the runtime cleanly during this audit, so the
earlier Finding 2 state changed and the live evidence was re-collected instead
of repeating stale claims:

- **Runtime now supervised and consistent:** `GET /api/v1/health` → HTTP 200,
  `pid: 11236`, `mode: "service"`, `supervisor: {manager: "runit", name: "xgpt",
  state: "running"}`, commit `0edb829…`, started `2026-12-15T14:36:00Z`;
  `sv status xgpt` → `run: xgpt: (pid 11236)` (new parent `runsv` pid 11228).
  **Finding 2 (health vs supervisor mismatch) is resolved live by the clean
  runit start**; no code change was needed for the current state.
- **Modified code is now loaded by the live process:** `opencode_bridge.py` and
  `router.py` mtimes are `17:57:53 +0330`; process start is `18:06:00 +0330`.
  Process cmdline: `.../python -m xgpt_os.launcher serve`, cwd
  `/.../usr/var/service/xgpt`; live env still has `XGPT_ENABLE_TERMUX_ACTIONS=0`.
  The working tree is still uncommitted (HEAD `0edb829`).
- **Fresh device readings:** battery now 23% `DISCHARGING`/`UNPLUGGED`
  (36.4 °C, GOOD, cycle 582); MemAvailable 5,466,484 kB; swap free 10,970,428 kB;
  storage unchanged 376 GB free (22% used). Android 17/API37, arm64-v8a,
  2412DPC0AG; Python 3.14.10, Git 2.56.1, Node v26.14.0, npm 12.2.2 unchanged.
  `rish -c id` still fails with `RISH_APPLICATION_ID` requirement; `adb devices`
  still lists no devices; `proot-distro login debian` re-verified → `DEBIAN_OK`,
  `13.8`, `aarch64`, Python 3.13.5, RC 0.
- **OpenCode restarted too:** new pid 11703/11894; `http://127.0.0.1:52031/`
  → HTTP 200, 9154 bytes. XGPT `/openapi.json` and `/docs` still return
  SPA HTML HTTP 200 (902 bytes); `/api/v1/runtime|capabilities|environment`
  still 401 without session; `/api/v1/nope` 404 JSON.
- **New live evidence in OpenCode log** (14:35 UTC): besides `Access denied by
  security policy` and `Free usage limit reached`, the CLI also emits
  `AI.Error: This model is not available in your country` (3 occurrences at
  14:29:19Z, 14:35:14Z, 14:35:21Z). Against the code before this addendum,
  `_classify_failure("AI.Error: This model is not available in your country")`
  returned `('bridge_error', True, None)` and
  `_access_block_category({"error":{"message":"This model is not available in
  your country"}})` returned `None` — the same misclassification defect for
  geographic region denials in both adapters.
- **Extended lowest-risk fix (uncommitted):** bridge `_classify_failure` now
  classifies country/region denial as non-retryable `region_blocked` with a
  clean message; `openai_compatible._REGION_MARKERS` now includes
  `not available in your country`; `router._safe_failure_message` already maps
  `region_blocked` to a Persian actionable message. Regression tests added:
  `test_bridge_region_denial_is_not_retried_and_has_a_clean_message`,
  `test_region_block_with_country_message_is_classified_as_region`.
- **Fresh targeted tests:** `pytest tests/test_opencode_bridge.py
  tests/test_gateway.py -q` → **68 passed**, RC 0 (4 new tests over the earlier
  66); pyflakes on all changed files → RC 0; `git diff --check` → RC 0.
- **Still UNVERIFIED / limits:** no provider request was forced to watch a live
  `policy_blocked`/`region_blocked` event in the new process (fix is proven by
  isolated stub tests; live classification will be observable on the next
  denied model attempt); UI visual inspection still UNVERIFIED (no browser /
  screenshot automation; no owner screenshots in session); Shizuku/rish still
  BLOCKED; `/openapi.json` HTML fallback still open; live runtime runs
  uncommitted code (dirty tree, commit field still `0edb829`); no commit/push
  performed.
