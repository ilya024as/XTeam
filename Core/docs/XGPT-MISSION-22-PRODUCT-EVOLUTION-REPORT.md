# XGPT Mission 22 — Product Evolution Report

**Date:** 2026-12-15
**Repository:** `/data/data/com.termux/files/home/work/XGPT-audit`
**Branch:** `main` · **HEAD:** `5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9` (dirty tree preserved; nothing committed)
**Baseline preserved:** Mission 18/18B/20/21 work intact — no reset/clean/stash/revert, no second backend, router, workspace, frontend or build system was created.

## 1. Mission 20 findings repaired

### F3 — repository self-access regression (fixed)
Mission 18 moved `workspace.file.read` to the canonical user workspace in
`data_dir`, so `SelfAccessDiagnostic` probing `Core/xgpt_os/app.py` through
that action got `file does not exist`. Fix: a separate read-only
`RepositoryReader` registered as the LOW-risk typed action
`repository.file.read` on the *same* `ExecutionGateway`, confined to
`REPO_ROOT` via the shared `_resolve_relative` confinement (traversal, secret
names, SKIP_DIRS, symlink escape all rejected), covered by the existing
`advanced.ops` grant group. The user workspace root was **not** widened.
Evidence: `Core/tests/test_mission22_fixes.py::test_f3_*` (read inside repo,
traversal/secret/symlink rejection, registration + permission coverage),
`test_self_engineering.py::test_self_access_missions_report_evidence_without_terminal_profile`.

### F1 — workspace filesystem errors leaked HTTP 500 (fixed)
`WorkspaceTools.write`/`_read_text_file` now raise typed
`WorkspaceAccessError` (permission) / `WorkspaceIOError` (other OS errors)
with safe messages that never carry host paths. The actions route maps them
to **403** (access) / **502** (I/O) with a fixed Persian detail; the file is
left unchanged (hash-verified in tests). Evidence:
`test_f1_*` in `test_mission22_fixes.py` (unit typed mapping + real HTTP
route mapping + no path leakage).

### F2 — human PTY and the single-mutation-path invariant (documented + proven)
`Core/docs/XGPT-SECURITY-INVARIANTS.md` I1 now documents the human interactive
PTY as an independent owner-session boundary: session cookie **and** CSRF on
every write, workspace-confined, gated by `enable_terminal_sessions`, and no
model route/tool/stream exists for it. AI shell access remains the typed,
classified `termux.shell.exec` behind `ExecutionGateway`/`ApprovalManager`.
Evidence: `test_f2_*` — anonymous GET 401, anonymous POST refused (403 CSRF,
nothing created), CSRF-less authenticated POST 403, no `pty` action registered,
model-actor execution of `pty.session.create`/`shell.session.create` denied.

### Regression found and fixed during Mission 22
`_resolve_relative(".")` rejected the workspace root itself, breaking
`GET /api/v1/workspace` listing. `.`/`./` now resolve to the root; traversal
is still rejected. Covered by `test_f2_workspace_route_reports_the_one_shared_workspace`.

## 2. Self-healing (evidence-bound, authority-graded)

New `Core/xgpt_os/core/healing.py` (`SelfHealingCoordinator`) consumes the
existing `SelfAudit`, `DashboardHealthAgent` and `SystemDiagnostics`
evidence — it invents nothing and edits no code/config/device:

- `SAFE_AUTO` — finding maps to an existing allowlisted `diagnostics.REPAIRS`
  repair; may run via `POST /api/v1/healing/apply-safe`, then re-plan is
  compared before/after and an audit row (`healing.safe.apply`) is written.
- `APPROVAL_REQUIRED` — real change outside the allowlist; named only, never executed.
- `OBSERVE` — informational; no action offered.
- `BLOCKED` — probe unavailable; recorded as a blocker, never a fake PASS.

`GET /api/v1/healing/plan` is read-only. The dashboard System panel gained a
«خودترمیمی» tab listing every item with level, cause, next step and raw
evidence, plus gateway/router integrity state. Architecture detail:
`XGPT-SELF-HEALING-ARCHITECTURE.md`.

## 3. ModelRouter / gateway integrity

New `Core/xgpt_os/core/gateway_integrity.py` verifies, from live `app.state`
references, that exactly one `ModelRouter` drives `unified_gateway.models`,
`mission_manager.router`, `diagnostics.router`, `autopilot.router` (or None)
and `self_engineering.graph_builder.model_router`, and that the unified
facade delegates to the single `ExecutionGateway`/`PolicyEngine`/
`MissionManager`. The overall gateway verdict **fails if the router verdict
fails**. Exposed at `GET /api/v1/gateway/integrity`, embedded in the healing
plan, and shown in the System panel. Live-app check observed: PASS (see §7).

## 4. Build Center (read-only)

New `Core/xgpt_os/core/build_center.py` + `GET /api/v1/build-center` +
`POST /api/v1/build-center/verify` (session+CSRF), surfaced as the «مرکز بیلد»
tab in System panel. It inventories the canonical build scripts, toolchain
command availability, the checksum-verified API-34 `android.jar` provenance,
signing-key presence (never contents), `runtime.zip`/`runtime.version`,
version consistency (`__version__` vs Manifest), and existing APK artifacts
with SHA-256. Verification delegates to the existing read-only
`android/verify_apk.sh`; artifact selection rejects any path-like input.
Building, delivering and installing stay CLI operations requiring explicit
owner approval (`policy.build_from_ui_allowed = false`).

## 5. Premium mobile RTL glass UI

Additive CSS layer in `Core/frontend/src/styles.css` (Mission 22 section):
deep-space gradient backdrop, glass topbar/sidebar/cards/mobile bottom bar
(translucency + blur with solid fallbacks), highlighted active nav states,
>=44px touch targets preserved, focus-visible rings, `prefers-reduced-motion`
respected. Navigation is unchanged: exactly 3 primary views
(`assistant`/`overview`/`terminal`), 14 registered views, drawer for the rest
— `navigation.test.ts` and `mobileRtl.test.ts` pass unmodified in contract.

**Honesty note (screenshots):** no Chromium/Playwright/browser binary exists
in this Termux environment (`chromium`, `google-chrome`, `playwright` all
absent), so pixel screenshots could not be captured. UI evidence is real
jsdom component tests (216 frontend tests), lint/typecheck, and live HTTP
API responses — recorded as such, not dressed up as visual device verification.

## 6. Professional PTY terminal UX

`PtyTerminal` toolbar now includes: live status + PID, Ctrl+C, clear,
copy-selection (real `getSelection()` + clipboard API), font-size controls
(A−/A+, 10–20px, applied to the live xterm instance), fresh-session restart,
and a footer stating the session belongs to this device and the model has no
access. Backend PTY behaviour (real shell, SSE streaming with cursor resume,
resize, exit codes, session limits, workspace confinement) is unchanged and
covered by `test_terminal_sessions.py`. Acceptance detail:
`XGPT-TERMINAL-UX-ACCEPTANCE.md`.

## 7. Verification evidence (this revision, observed)

| Gate | Command | Result |
|---|---|---|
| Mission 22 targeted backend | `pytest tests/test_mission22_fixes.py tests/test_workspace_tools.py tests/test_permission_center.py tests/test_capsule_version.py tests/test_terminal_sessions.py tests/test_mission18_runtime.py -q` | PASS (68 tests) |
| Full backend suite | `pytest tests/ -q` | see §8 (PENDING at first write) |
| pyflakes | `pyflakes xgpt_os tests` | PASS RC 0 (before full-suite run) |
| Frontend tests | `vitest run` (38 files) | PASS — 216 tests |
| Frontend lint | `eslint src` | PASS RC 0 |
| Frontend typecheck | `tsc -b` | PASS RC 0 |
| Frontend build | `tsc -b && vite build && stamp-build` | see §8 |
| Live integrity smoke | `create_app` temp settings → `gateway_integrity(state)` | PASS, failed=[]; healing plan SAFE_AUTO=1 (`capabilities.recheck`) |
| Toolchain | `bash android/builder/verify_toolchain.sh` | PASS (`TOOLCHAIN VERIFY OK`) |

Version raised for this release: `0.3.1`/`107` → **`0.3.2`/`108`**
consistently in `Core/xgpt_os/__init__.py`, `AndroidManifest.xml`,
`build.gradle.kts`, `Core/package.json`, `Core/frontend/package.json`,
`Core/package-lock.json`.

## 8. APK delivery (updated after build)

APK build/validation/delivery evidence is recorded in
`XGPT-ANDROID-RELEASE-REPORT.md`. **Device update-install was NOT performed**
(it requires explicit owner approval + Android system confirmation); the
device state therefore remains `DEVICE_INSTALL = UNVERIFIED`.

## 9. Delivery table

| Feature | Implemented | Tested | Device Verified | Evidence | Remaining Risk |
|---|---|---|---|---|---|
| F3 repository reader (gateway-registered, scoped) | Yes | Yes (unit + gateway + HTTP) | No (no device install) | `test_f3_*`, `test_self_engineering` self-access | Low |
| F1 typed workspace errors → 403/502, no leak | Yes | Yes (unit + HTTP route) | No | `test_f1_*` | Low |
| F2 human-PTY boundary documented + proven | Yes (docs I1 + tests) | Yes | No | `test_f2_*`, invariants I1 amendment | Low |
| Self-healing plan + safe apply + audit | Yes | Yes (plan classify, fake-heal audit, no-op) | No | `test_healing_*`, System panel tab | Medium — real repairs depend on allowlist behaviour per runtime |
| Gateway/ModelRouter integrity | Yes | Yes (PASS live app + tamper detection) | No | `test_gateway_integrity_*`, route | Low |
| Build Center read-only inventory/verify | Yes | Yes (snapshot, traversal rejection, routes) | No | `test_build_center_*`, System panel tab | Low |
| Premium RTL glass UI (3 primary views kept) | Yes | Yes (216 vitest, lint, typecheck) | No — no browser/device available | vitest suites; screenshots BLOCKED (no chromium/playwright) | Medium — visual polish unverified on real WebView |
| PTY professional toolbar (copy/font/status) | Yes | Yes (TerminalPanel tests) | No | `TerminalPanel.test.tsx` | Low |
| APK 108 build + verify + Downloads delivery | Yes (see release report) | Yes (verify_apk.sh) | No | `XGPT-ANDROID-RELEASE-REPORT.md` | Medium — update install pending owner |
| Device update install (data preserved) | No — approval required | N/A | **UNVERIFIED** | stopped at approval boundary by design | High until owner confirms |

## 10. Non-operations performed

No commit, no push, no git reset/clean/stash/checkout, no live service
restart, no live database mutation, no Shizuku/ADB/device mutation, no APK
install. Live runtime (pid 26847, commit `fd4433d…`, started
`2026-12-15T15:25:33Z`) still serves version 0.3.1 and was only read via
`GET /api/v1/health` (HTTP 200).
