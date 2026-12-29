# XGPT Mission 20 — Pre-Commit Engineering Acceptance Report

**Date:** 2026-12-15
**Repository:** `/data/data/com.termux/files/home/work/XGPT-audit`
**Branch:** `main`
**HEAD:** `5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9`
**Working tree:** dirty (uncommitted Mission 18 + Mission 18B changes — 17 tracked files modified, 11 untracked files visible after this report was added)
**Audit type:** pre-commit, read-only against the live product; all runtime tests used temporary databases and temporary workspaces.
**Operations not performed:** no commit, no push, no reset/clean/stash/checkout, no APK install/rebuild, no live runtime restart, no live database migration/write, no Shizuku/ADB/device mutation.

---

## 1. Executive Verdict

**Pre-commit audit result: FAIL / NOT READY FOR COMMIT.**

The core Mission 18 / 18B requirements are substantially implemented and evidenced: one canonical workspace, read-only runtime supervisor, three primary mobile sections, Debian-first Two-Plane detection, real Debian proot execution, the full Workspace scenario, and gateway/approval coverage for AI-facing paths. However, the full backend suite failed one real regression, and this audit also found two additional issues that require owner decision/fix before commit:

1. **Finding F3 (blocking regression found by the full backend suite):** `tests/test_self_engineering.py::test_self_access_missions_report_evidence_without_terminal_profile` fails because Mission 18 moved the `workspace.file.read` root from the project checkout to `data_dir/shell-workspace`; `SelfAccessDiagnostic._repository_read()` still probes `Core/xgpt_os/app.py` through that gateway action and now gets `DENIED: ValueError: file does not exist`, so the self-access report no longer contains `دسترسی خواندن مخزن: VERIFIED`. Reproduced individually with RC 1.
2. **Finding F1 (error-semantics defect, in this batch's route/workspace integration):** a workspace write when the workspace directory is not writable returns an unhandled **HTTP 500** instead of a typed 4xx/502 response. The write did **not** succeed and no security boundary was bypassed, but the API leaks an internal error path (`WorkspaceTools.write` `OSError` is not mapped by the actions route).
3. **Finding F2 (strict gateway-integrity interpretation, pre-existing):** the human interactive PTY terminal routes (`/api/v1/shell/sessions*`) deliberately execute commands without `ExecutionGateway`/`ApprovalManager`; they are owner-session authenticated, CSRF-protected, workspace-confined, and no model tool can invoke them. `Core/xgpt_os/device/pty_sessions.py` documents this as the separate *human* shell path, but `Core/docs/XGPT-SECURITY-INVARIANTS.md` I1 states there is no exception list; Mission 20's literal "no path may bypass ExecutionGateway/ApprovalManager" is therefore **not strictly satisfied** by the pre-existing human terminal. Every AI-facing environment/workspace/action path audited does go through the gateway and approval flow.

Additional non-code limitations are recorded in §7 (stale APK, no device/visual verification, live runtime still serves an older commit, capsule-owned Linux blocked by SELinux, `ruff` unavailable in the local venv).

**Required gates observed on this revision:**

| Gate | Result | Evidence |
|---|---|---|
| Targeted backend suite (389 tests) | **PASS** — RC 0 | 389 dots, `TARGETED_RC=0`, `/data/data/com.termux/files/usr/tmp/opencode/m20-targeted-backend.log` |
| Full backend suite (`tests/ -q`) | **FAIL** — RC 1, **1110 passed / 1 failed** (1111 total) | `/data/data/com.termux/files/usr/tmp/opencode/m20-pytest-full.log` + `.rc`; failing test `test_self_engineering.py::test_self_access_missions_report_evidence_without_terminal_profile` |
| Frontend tests | **PASS** — 38 files / 214 tests, RC 0 | `/data/data/com.termux/files/usr/tmp/opencode/m20-frontend-test.log` |
| Frontend lint | **PASS** — RC 0 | `m20-frontend-lint.log` |
| Frontend typecheck | **PASS** — RC 0 | `m20-frontend-typecheck.log` |
| Frontend build | **PASS** — RC 0, stamp `0d8371e74af1787a` | `m20-frontend-build.log` |
| Python static check (`pyflakes xgpt_os tests`) | **PASS** — RC 0, empty output | `m20-pyflakes.log` |
| CI Ruff command | **NOT RUN** — `No module named ruff` in `.venv` | `m20-ruff.log` (RC 1) |
| `git diff --check` | **PASS** — RC 0 | direct command |
| Secret-pattern scan of diff + untracked files | **PASS** — 0 hits | direct command (`SECRET_HITS 0`) |
| Existing APK verify script | **PASS** for the existing artifact, but artifact is stale (§7) | `m20-verify-apk.log`, `APK VERIFY OK`, RC 0 |

---

## 2. Repository State and Changes Audited

```text
git rev-parse --show-toplevel -> /data/data/com.termux/files/home/work/XGPT-audit
git branch --show-current      -> main
git rev-parse HEAD             -> 5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9
git diff --check               -> RC 0
```

Tracked changes (17 files, +331 / -35): `Core/docs/XGPT-ENGINEERING-REGISTRY.json`, `Core/docs/XGPT-N4-CAPSULE-LINUX-PROPOSAL.md`, `Core/docs/XGPT-VERIFICATION-LOG.md`, `Core/frontend/src/{App.tsx,EnvironmentPanel.tsx,TerminalPanel.tsx,api.ts,navigation.test.ts,styles.css}`, `Core/xgpt_os/api/routes/{__init__.py,shell.py,system.py}`, `Core/xgpt_os/app.py`, `Core/xgpt_os/config.py`, `Core/xgpt_os/core/dashboard_health.py`, `Core/xgpt_os/device/{environment.py,shell.py}`.

Untracked files before this report (10): the six Mission 18/18B architecture/readiness/strategy documents, `Core/frontend/src/WorkspacePanel.tsx`, `Core/frontend/src/WorkspacePanel.test.tsx`, `Core/tests/test_mission18_runtime.py`, and `Core/xgpt_os/core/runtime_supervisor.py`.

`android/` is unchanged versus HEAD (`git diff --stat -- android` empty; no untracked android files).

### Live runtime identity observed (not modified, not restarted)

```text
GET http://127.0.0.1:41813/api/v1/health
{"service":"xgpt-os","version":"0.3.1","commit":"fd4433d1e1f5246aef6142cfc7d28304c47dde27",
 "status":"ok","bind":"127.0.0.1","port":41813,"pid":26847,"uptime_seconds":6944.44,
 "mode":"service","supervisor":{"manager":"runit","name":"xgpt","state":"running"}}
```

The running service advertises commit `fd4433d…`, **older than the audited working tree** (`5d0f9fd` + uncommitted Mission 18/18B). No live route demonstrated the uncommitted changes; live behavior of Mission 18/18B remains UNVERIFIED until an owner-approved deploy/restart.

---

## 3. Two-Plane Linux Runtime Evidence

Classification was checked through `EnvironmentManager.detect()` / `linux_runtime_plan()` and, where applicable, by actually running inside the real proot Debian process — not from configuration names alone.

### 3.1 Real host (Termux + proot-distro with Debian installed)

Isolated temporary state directory, read-only detection:

```text
REAL_HOST profile= debian-proot ready= True real= True current_process_linux= False next= None blockers= 0 evidence_host= termux capsule= False
REAL_HOST_DETECT host= termux flavour= termux distros= ['debian', 'ubuntu'] proot= /data/data/com.termux/files/usr/bin/proot-distro
```

Read-only real Debian probe:

```text
proot-distro login debian -- sh -lc '...'
RC 0
ID=debian VERSION=13
Linux localhost 6.17.0-PRoot-Distro ... aarch64 GNU/Linux
container=proot-distro
PROOT_L2S_DIR=/data/data/com.termux/files/usr/var/lib/proot-distro/containers/debian/rootfs/.l2s
uid=0(root)
```

So the host's real Linux availability is proven by an actual executed guest process, while `current_process_linux=False` correctly says the XGPT host process itself is not Linux.

### 3.2 Actual process inside Debian (`debian-container`)

Running the environment detector from inside `proot-distro login debian` (with the host Python venv binary path visible; read-only):

```text
env container=  PROOT_L2S_DIR= True
host= proot flavour= proot
plan= {'strategy':'debian-first-two-plane','preferred_distro':'debian','distro':'debian',
       'profile':'debian-container','current_process_linux':True,'real_linux_available':True,
       'ready':True,'next_action':None,'blockers':[],
       'reason':'این پردازه داخل کانتینر واقعی لینوکس (debian) اجرا می‌شود.',
       'evidence':{'host':'proot','runtime_flavour':'proot', ... 'os_release_id':'debian',
                   'os_release_version':'13','capsule':False}}
CONTAINER_PROBE_RC=0
```

### 3.3 Isolated profile contract (`debian-prereq-missing`, `debian-proot-pending`, `debian-proot`)

Using a temporary fake Termux prefix and injected `which` (no host mutation), saved in `m20-profiles.log`:

```text
PREREQ_MISSING  profile= debian-prereq-missing ready= False real= False current_process_linux= False next= bootstrap
PROOT_PENDING   profile= debian-proot-pending  ready= False real= False current_process_linux= False next= install
PROOT_INSTALLED profile= debian-proot         ready= True  real= True  current_process_linux= False next= None
```

The same contract is asserted by `tests/test_mission18_runtime.py::test_debian_first_linux_runtime_contract` (passed in the targeted run).

### 3.4 `capsule-android` (Plane A standalone capsule model)

Isolated capsule simulation (`XGPT_CAPSULE=1`, Termux env vars removed), temporary data dir:

```text
PLANE_A_HOST linux FLAVOUR embedded
PLANE_A_LINUX capsule-android ready= False next= capsule-bridge real= False
PLANE_A_SUPERVISOR READY linux= WARN workspace= PASS
PLANE_A_PTY_OPEN 200
PLANE_A_PTY_ECHO True
PLANE_A_RC=0
```

The embedded capsule runtime is never labelled Linux: profile `capsule-android`, `ready=False`, `real_linux_available=False`, next action `capsule-bridge`; the supervisor's `linux` check is non-critical `WARN` while `workspace` is `PASS`.

### 3.5 `linux-host` classification

Simulation with Termux/proot environment variables removed and no proot lookup:

```text
host= linux flavour= linux
profile= linux-host current_process_linux= True ready= True
```

This is a classification simulation (there is no non-Termux Linux host on this device); it is not claimed as a live platform observation.

---

## 4. Full Workspace Scenario (AI create → Terminal → Debian read/modify → AI read → Git)

Executed against an isolated `TestClient` app with a temporary data directory and a temporary git repository created as the canonical workspace (`m20_ws_debian_probe.py`). The Debian step ran a real `proot-distro login debian` through the approval-gated `environment.exec` action.

Observed output:

```text
STEP1_AI_WRITE executed AI_ORIGINAL_M20
STEP2_TERMINAL_READ True
STEP3_DEBIAN_READ 0 AI_ORIGINAL_M20
STEP4_DEBIAN_WRITE 0 DEBIAN_UPDATED_M20
STEP5_AI_READ 200 DEBIAN_UPDATED_M20
STEP6_GIT_STATUS 200 ## master | ?? m20-two-plane.txt
ENV_LEAK_PROBE NOT_LEAKED('')
PERMISSION_DENIED_FIRST 200 {"status":"approval_required","action_id":"workspace.file.write","approval_id":"…"}
```

Then the script crashed on the permission-denied step because the approved write returned an unhandled HTTP 500 and the default `TestClient` re-raised the server exception (this is Finding F1, reproduced cleanly in §6). Steps 1–6 above completed before that failure.

Details:

1. **AI create:** `workspace.file.write` required approval; after explicit approval it wrote `m20-two-plane.txt` into the canonical workspace (`AI_ORIGINAL_M20`).
2. **Terminal read:** a real PTY session opened in the same workspace; `cat m20-two-plane.txt` displayed the AI-written content.
3. **Debian read:** `environment.exec` with `distro=debian`, `shell=true` ran inside real proot Debian and read the same file (exit 0; host path is bind-visible inside proot).
4. **Debian modify:** the same Debian action rewrote the file to `DEBIAN_UPDATED_M20`, observed on the host workspace immediately.
5. **AI read-back:** `workspace.file.read` returned `DEBIAN_UPDATED_M20`.
6. **Git detection:** `workspace.git.status` detected the new untracked file (`?? m20-two-plane.txt`). (The temporary repo's default branch is `master`; the canonical repository is on `main`.)
7. **Secret isolation probe:** a dummy host secret (`XGPT_TEST_DUMMY_SECRET=M20_DUMMY_SECRET_VALUE`) set in the host process did not appear inside the Debian exec (`printenv` returned empty; `NOT_LEAKED`). A direct standalone check also showed `0` bytes and `unset` for `TERMUX_VERSION`.

**Status:** Workspace scenario **VERIFIED** for read/modify/Git through the real Debian proot runtime in isolated test state.

---

## 5. Test and Static Gate Evidence

### 5.1 Targeted backend suite — 389 passed, RC 0

Command (from `Core/`):

```bash
.venv/bin/python -m pytest \
 tests/test_mission18_runtime.py tests/test_environment.py tests/test_capsule_model_env.py \
 tests/test_workspace_tools.py tests/test_runtime_integration.py tests/test_shell_service.py \
 tests/test_terminal_sessions.py tests/test_unified_gateway.py tests/test_user_actions_gateway.py \
 tests/test_security.py tests/test_approval_flow.py tests/test_gateway.py \
 tests/test_device_security_invariants.py tests/test_single_runtime_identity.py \
 tests/test_capsule_canonical_runtime.py tests/test_capsule_runtime_bridge.py \
 tests/test_runtime_routes.py tests/test_runtime.py tests/test_runtime_cli.py \
 tests/test_runtime_probe.py tests/test_runtime_verify.py tests/test_runtime_evidence.py \
 tests/test_permission_center.py tests/test_views_integrity.py tests/test_guardian_covers_all_views.py \
 tests/test_dashboard_health.py tests/test_security_headers.py -q
```

Result: **389 dots / 389 passed, RC 0** (`m20-targeted-backend.log`; `TARGETED_RC=0`). (The repository config already sets `addopts = "-q"`; passing another `-q` suppresses the summary line, so the count is derived from the 389 test dots and the process exit code is 0.)

### 5.2 Full backend suite — FAIL, RC 1 (1110 passed / 1 failed / 1111 total)

Command (from `Core/`, wrapped so the real exit code is captured):

```bash
.venv/bin/python -m pytest tests/ -q
# wrapper wrote actual RC to m20-pytest-full.rc
```

Observed result: **RC 1** (`m20-pytest-full.rc` = `1`), progress log contains **1111 test marks, 1 failure, 0 errors, 0 skipped** (`m20-pytest-full.log`). Failing test:

```text
FAILED tests/test_self_engineering.py::test_self_access_missions_report_evidence_without_terminal_profile
```

Failure detail:

```text
assert "دسترسی خواندن مخزن: VERIFIED" in report
E AssertionError: assert 'دسترسی خواندن مخزن: VERIFIED' in
'گزارش دسترسی واقعی XGPT ... - تشخیص بومی Termux: VERIFIED ... - اطلاعات Git: VERIFIED · main ...'
```

Individual reproduction (`m20-fail-repro.log`, **RC 1**):

```bash
.venv/bin/python -m pytest \
  tests/test_self_engineering.py::test_self_access_missions_report_evidence_without_terminal_profile -q
```

Root cause (confirmed from source + isolated diagnostic probe): `SelfAccessDiagnostic._repository_read()` executes gateway action `workspace.file.read` with path `Core/xgpt_os/app.py`. Mission 18 changed `WorkspaceTools` root to `settings.workspace_dir` (`data_dir/shell-workspace`), which is an empty workspace in normal app startup (only the standalone package's `standalone.py` seeds from `project.tar.gz`). The diagnostic therefore returns:

```text
repository_read = {'state': 'DENIED', 'evidence': ['workspace.file.read refused: ValueError: file does not exist']}
```

so the self-access report no longer proves repository read. The targeted 389-test batch did not include `test_self_engineering.py`; the full suite caught this regression.

### 5.3 Frontend gates

From `Core/frontend/`, all on the current tree:

```text
npm test                 -> Test Files 38 passed (38); Tests 214 passed (214); RC 0
npm run lint             -> RC 0
npm run typecheck        -> RC 0
npm run build            -> RC 0; built in 648ms; stamp-build: 83 source files → 0d8371e74af1787a
```

Logs: `m20-frontend-test.log`, `m20-frontend-lint.log`, `m20-frontend-typecheck.log`, `m20-frontend-build.log`.

### 5.4 Static checks

```text
Core/.venv/bin/python -m pyflakes xgpt_os tests     -> RC 0, empty output (m20-pyflakes.log)
git diff --check                                    -> RC 0
Secret-pattern scan (diff + untracked text files)   -> SECRET_HITS 0
Core/.venv/bin/python -m ruff check xgpt_os tests ../Installer.py ../request.py
                                                    -> RC 1: "No module named ruff" (not installed)
```

Ruff was not required in the Mission 20 gate list but is the CI command recorded earlier; it could not be reproduced locally because `ruff` is absent from the venv.

---

## 6. Lifecycle and Security Audit

All probes below used isolated `TestClient` apps with temporary SQLite databases/workspaces (`m20_lifecycle_probe.py`, `m20_plane_a_probe.py`, plus direct gateway checks).

| Case | Observed evidence | Verdict |
|---|---|---|
| Termux unavailable / standalone capsule | Plane A probe: `host=linux`, `flavour=embedded`, profile `capsule-android`, `ready=False`, next `capsule-bridge`; supervisor `linux=WARN`, `workspace=PASS`; PTY still works (`PLANE_A_PTY_ECHO True`). | **PASS** |
| Debian missing / prerequisite missing | Contract test + `m20-profiles.log`: `debian-prereq-missing` → next `bootstrap`; `debian-proot-pending` → next `install`. `environment.bootstrap` / `environment.install` are HIGH-risk, `model_callable=False`; `tests/test_environment.py` and `test_mission18_runtime.py` passed in the targeted suite. | **PASS** |
| Install pending / concurrency | `EnvironmentManager.start_install` holds a single job lock. Concurrent probe: second `start_install` raised `RuntimeError: یک نصب محیط از قبل در حال اجراست`; the runner was called once (`calls=[['/fake/bin/proot-distro','install','debian']]`). Covered also by `test_already_installed_and_in_progress_are_not_started_twice` and stale-state reconciliation tests (targeted suite passed). | **PASS** |
| Runtime process terminated | Opened PTY, sent `exit`: `sess.alive` became `False`; subsequent input returned **409** `{"detail":"this terminal session has already ended"}`. | **PASS** |
| App restart | New app instance on the same data dir: `GET /api/v1/shell/sessions` → `{"items":[],"max_sessions":4}`; old session id input → **404** `نشست ترمینال پیدا نشد یا بسته شده است.` (PTY sessions are in-memory and do not survive restart; DB/auth state persists). | **PASS** |
| Workspace permission denied | Workspace directory set to `0500`; approved `workspace.file.write` returned **HTTP 500 Internal Server Error** (unhandled `OSError` from `path.write_bytes` in `WorkspaceTools.write`, not caught by `execute_registered_action` which handles `ApprovalRequired`/`PolicyDenied`/`ValueError`/`RuntimeError`). The file was not written and no approval/security bypass occurred. | **FINDING F1** |
| Unauthorized execution | Anonymous `GET /api/v1/environment` → **401**; unapproved `POST /api/v1/actions/environment.exec/execute` → `{"status":"approval_required","approval_id":…}`; no execution occurred. Model policy denies non-`model_callable` actions; `environment.exec` is `model_callable=True` but HIGH risk and therefore requires approval. Targeted gateway/security suites (including `test_unified_gateway.py`, `test_user_actions_gateway.py`, `test_approval_flow.py`, `test_device_security_invariants.py`) passed. | **PASS** |
| Expired approval | Created approval for `environment.exec`, moved `approvals.expires_at` into the past in the temp DB, then executed with that approval: **403** `Approval is invalid, expired, mismatched, or already used`. | **PASS** |
| Expired session | Moved temp session row's `expires_at` into the past: old row was removed (`old_row_present=False`), token changed (`token_changed=True`), and a new session row exists only through the existing paired-device re-entry path; a fresh anonymous request for `/api/v1/environment` returned **401**. Existing expiry/renewal tests in `test_security.py` passed in the targeted suite. | **PASS** (old session not resurrected; trusted-device re-entry issues a new session by design) |
| Concurrent environment requests | Same single-job lock evidence as “install pending” above; concurrent install attempt refused, no duplicate runner call. | **PASS** |

### Gateway / execution path integrity

Source audit on the working tree:

- Environment operations are registered through `ExecutionGateway` in `xgpt_os/device/environment.py`:
  - `environment.status` — LOW, read-only, `model_callable=False`.
  - `environment.bootstrap` — HIGH, `model_callable=False`.
  - `environment.install` — HIGH, `model_callable=False`.
  - `environment.exec` — HIGH, `model_callable=True` (therefore requires explicit approval; execution refuses unlisted/uninstalled distros and shell mode only runs inside the container).
- Workspace operations are registered through `ExecutionGateway` in `xgpt_os/core/tools.py`: read/list/search/git/diff are LOW read-only; `workspace.file.write` is HIGH, `model_callable=False`; test/build MEDIUM, `model_callable=False`.
- `POST /api/v1/actions/{action_id}/execute` (`xgpt_os/api/routes/permissions.py`) requires a session and routes through `UnifiedGateway.execute` → ExecutionGateway/PolicyEngine/ApprovalManager. `PolicyEngine.decide` returns DENY for unknown/non-`model_callable` model calls, DENY for RESTRICTED, REQUIRE_APPROVAL for MEDIUM/HIGH, ALLOW only for low-risk registered actions.
- No API route was found that directly calls `EnvironmentManager.exec_in_distro`/`start_install`/`bootstrap` or `WorkspaceTools.write` outside the gateway registration. The only environment GET route (`/api/v1/environment`) is read-only and session-protected.
- Human terminal PTY routes (`/api/v1/shell/sessions*`) are session-authenticated, CSRF-protected for mutations, bounded to the canonical workspace cwd and scrubbed environment; they are owner-interactive human routes, not model-callable actions. `pty_sessions.py` explicitly documents two separate shell paths (model path through policy/approval vs human PTY path with no gateway action) so a model cannot borrow the human shell. However, the human PTY route does execute commands outside `ExecutionGateway`/`ApprovalManager`, which contradicts a strict reading of Mission 20's "no path may bypass" requirement and is not listed as an exception in `XGPT-SECURITY-INVARIANTS.md` I1. This is pre-existing (introduced with the Mission 17 runtime integration), not added by Mission 18/18B.

**Gateway integrity verdict: PASS for all AI-facing environment/workspace/action paths; ARCHITECTURAL EXCEPTION (Finding F2) for the pre-existing owner-authenticated human PTY path, which requires an explicit owner/architecture decision or I1 documentation update.** Finding F1 affects error mapping only, not authorization or execution containment.

---

## 7. Limitations, Unverified Items, and Open Risks

1. **Finding F1 — workspace permission-denied returns HTTP 500.** `WorkspaceTools.write` performs `path.parent.mkdir(...)` / `path.write_bytes(...)` without translating `OSError`; the action route catches `ValueError`/`RuntimeError` but not `OSError`. Recommended before commit: map filesystem `PermissionError`/`OSError` to a typed 4xx/502 error (and add a regression test), or explicitly record as accepted known limitation.
2. **Finding F3 — full-suite regression: workspace root move breaks repository self-read evidence.** `SelfAccessDiagnostic._repository_read()` still calls `workspace.file.read` for `Core/xgpt_os/app.py`, but the action now runs inside `data_dir/shell-workspace` rather than the project checkout. Normal app startup creates no seeded copy (only `standalone.py` seeds in the packaged runtime), so repository read returns `DENIED: ValueError: file does not exist` and the full suite test fails. Fix options: seed/sync the reviewed project snapshot into the workspace on normal startup, or change the self-access diagnostic to use a repository-scoped read-only path/action while preserving the I1 gateway boundary, and add `test_self_engineering.py` to the targeted gate list.
3. **Finding F2 — human PTY terminal is a gateway bypass by design.** `Core/xgpt_os/api/routes/shell.py` owns `/api/v1/shell/sessions*` backed by `PtySessionManager`; the authenticated human types commands executed by a real PTY without an `ExecutionGateway` action or approval. The module docstring describes the separation, and no model tool can reach it, but `SECURITY-INVARIANTS.md` I1's "no exception list remains" wording is inconsistent with this pre-existing path. Owner should explicitly accept it as the human-terminal exception (and document it in I1) or require a gateway design change.
4. **APK is not rebuilt for this revision and is stale.** Existing artifact: `android/app/build/outputs/xgpt.apk`, 34,362,495 bytes, sha256 `8df30ca925dba62b709d1d35a564c94de671e12feaf362058c6957095413e430`, `runtime.version` `202612122056` (2026-12-12); aapt badging shows `versionCode='106'` while the manifest is 107. `android/verify_apk.sh --require-runtime` → `APK VERIFY OK` RC 0 only proves the *existing* artifact's internal checks, not that it contains Mission 18/18B. Local rebuild remains blocked (no `android.jar`/Gradle/Kotlin/aapt2/d8 in this environment).
5. **Device/UI verification UNVERIFIED.** No APK install was performed (requires owner approval); no on-device Debian execution from a rebuilt capsule/APK; no visual/screenshot UI review (no browser/screenshot harness and no owner screenshots in this session). Mobile layout is supported by automated frontend tests and source CSS checks only.
6. **Capsule-owned Linux remains BLOCKED.** SELinux `execute_no_trans` on app-private data at targetSdk 34 prevents the standalone capsule from owning an extracted Linux rootfs (BLOCK-13/BLOCK-16/BLOCK-17). The two-plane strategy (Plane A capsule + human bridge; Plane B Termux proot Debian) is honest but does not remove that platform blocker.
7. **Live runtime is older than HEAD.** Running process pid 26847 advertises commit `fd4433d…` (pre-Mission-18/18B). No restart was performed; live behavior of the uncommitted changes is therefore UNVERIFIED until owner approval.
8. **Ruff unavailable.** The CI Ruff command could not run locally (`No module named ruff`, RC 1). Pyflakes passed with zero findings. If CI requires Ruff, install/run it before or in CI.
9. **Isolated vs live state.** All lifecycle/permission/approval/concurrency tests used temporary databases/workspaces and isolated TestClient apps; no live DB rows, live workspace, live runtime, APK, or device were mutated. The Debian read/modify scenario did execute a real proot Debian guest process, but against the temporary workspace path shared by proot.
10. **Temp-dir probe script nuance.** `m20_ws_debian_probe.py` exited with a traceback on the permission-denied step because the app returned an unhandled 500 (Finding F1); all six scenario steps printed successful evidence before that point. A separate controlled lifecycle probe with `raise_server_exceptions=False` cleanly reproduced the 500. This is recorded as-is rather than hidden.

---

## 8. Owner Decision Points

1. **Fix F3 before commit (blocking):** restore repository self-read evidence after the canonical workspace root change, or otherwise make the self-access diagnostic truthful under the new workspace model; re-run `tests/test_self_engineering.py` and the full suite.
2. **Accept F1 as a known limitation, or fix F1 first?** (Recommended: map workspace filesystem `OSError` to a typed error and add a regression test before committing.)
3. **Confirm F2:** explicitly accept the pre-existing human PTY terminal as an owner-authenticated gateway exception (and update I1 documentation), or request a design change. Confirm the strict Mission 20 gateway criterion is interpreted for AI/action paths only.
4. **Approve commit/push** of the Mission 18 + 18B changes (including this report, verification log and registry updates) — no commit/push was done without approval.
5. **Approve any next step** for APK rebuild/install/device verification and any live runtime restart/deploy; these remain blocked/needing approval.

*End of Mission 20 pre-commit audit report. No commit, push, install, restart, migration, or destructive operation was performed.*
