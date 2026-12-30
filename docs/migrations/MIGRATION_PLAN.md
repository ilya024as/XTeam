# Migration Plan (Mission 1)

This plan moves the device from the current OpenCode-centred setup to the XGPT OS target in `docs/architecture/TARGET_STATE.md`. It is written so that each phase can be verified, rolled back, and resumed. No phase deletes a previous installation.

## 0. Non-negotiable rules for every phase

1. **Backup before change.** Each phase that modifies a file first copies it to `~/work/XGPT/backups/<UTC-timestamp>-<phase>/` and writes a `manifest.json` (original path, backup path, SHA-256, mode).
2. **Copy, never move, user data.** Originals stay in place until the new install passes verification and the user approves cutover.
3. **Verify, then cut over.** The `xgpt` launcher becomes primary only after the new engine, FreeToken integration, and runtime verification pass.
4. **Never delete** the previous OpenCode installation, `~/.config/opencode`, authentication, plugins, `~/work/xgpt-integration`, or any backup. Retirement is a separate, explicitly approved step that is out of scope here.
5. **Idempotent.** Running a phase twice produces the same state and does not duplicate services, PATH lines, or config blocks.
6. **Resumable.** Each phase writes a state file (`~/work/XGPT/runtime/state/migration.json`) with `pending | running | verified | failed`, so an interrupted run resumes at the right step.
7. **Logs and reports.** Human log to `~/work/XGPT/runtime/logs/`; machine report JSON to `~/work/XGPT/runtime/reports/`. Secrets are redacted.

## 1. Discovery (read-only; already implemented for host checks)

| Item | How it is found | Current status |
|---|---|---|
| Host architecture, OS, toolchain | `scripts/bootstrap/preflight.sh` | implemented, unit-tested |
| Existing `~/work/XGPT` | `preflight.sh` presence check | implemented |
| Existing `~/work/xgpt-integration` (preserved) | `preflight.sh` presence check | implemented; never written |
| OpenCode binary and version | `command -v opencode`, `opencode --version` (to be added to `xgpt-doctor.sh`) | planned (Phase 2) |
| OpenCode source (npm, Termux `pkg`, `.deb`) | inspect the binary path and package manager records | planned (Phase 2) |
| Global OpenCode config and auth | presence and file listing of `~/.config/opencode` (**no content read**) | planned (Phase 2) |
| Persisted XGPT DB | `~/.local/share/xgpt-os/xgpt.sqlite3` presence | implemented (preflight) |

## 2. Phases

### Phase 0 — Audit, target, and safety gate (this milestone)
- **Changes:** docs under `docs/audit`, `docs/architecture`, `docs/migrations`, `docs/roadmap`; `scripts/bootstrap/preflight.sh`; tests under `tests/unit/` and `Core/tests/test_persian_mission_cases.py`.
- **Verify:** `python3 -m unittest discover -s tests/unit`; `Core/.venv/bin/python -m pytest tests/test_persian_mission_cases.py`; real host `preflight.sh` run (read-only).
- **Rollback:** `git revert` of the milestone commit; nothing on the device changes.
- **Status:** completed in the repository. Device status: not run (no device in the sandbox).

### Phase 1 — Installer foundation (next)
- **Scripts (to create):** `scripts/install/install-xgpt.sh`, `scripts/backup/backup-xgpt.sh`, `scripts/diagnostics/xgpt-doctor.sh`, `scripts/verify/verify-xgpt.sh`, `scripts/repair/repair-xgpt.sh`, `scripts/upgrade/upgrade-xgpt.sh`. Each supports `--dry-run` and `--json`.
- **Install steps:** run `preflight.sh`; refuse root; create `~/work/XGPT/{runtime/{state,logs,reports,secrets},backups,opencode,.opencode}` with mode `0700` for secret paths; never create or edit files inside `~/work/xgpt-integration`.
- **Verify:** unit tests against a temporary HOME; idempotency (second run changes nothing, checked by a manifest diff); workspace ownership test; secret-redaction test.
- **Rollback:** the installer records every created path in `manifest.json`; `repair-xgpt.sh --rollback <id>` removes only paths it created (never pre-existing ones), and restores backed-up files from the manifest.

### Phase 2 — OpenCode engine migration
1. **Discover** the current binary, version, and source (Phase 1 doctor).
2. **Back up** `~/.config/opencode/` (copy into `backups/…/opencode-config/`), `PATH` shell rc files (copy), and any `cli.json` written by `Core/scripts/install-opencode-termux.sh`.
3. **Install** the XGPT-managed engine into `~/work/XGPT/opencode/engine/` at a pinned version. Verify SHA-256 of the artifact before extraction. The candidate source and version are an open item (roadmap M3): npm registry package or Termux package, decided by an inspection of the package metadata.
4. **Configure** project-scoped `~/work/XGPT/.opencode/opencode.json` (template from `opencode/config/opencode.json.template`). It holds the provider entry for FreeToken with `{file:…}` secret reference, and no inline secret. The template is verified against the official config schema (`https://opencode.ai/config.json`) during Phase 2.
5. **Verify:** `engine --version` matches the pin; `engine` starts with the XGPT config only (`OPENCODE_CONFIG`-free) and reports the provider; a no-network smoke runs; global config checksum before and after is identical (proves no global write).
6. **Cut over:** only after verification, `~/work/XGPT/bin/xgpt` becomes the primary entry point. The legacy `opencode` command is untouched. `xgpt engine` gives the explicit developer path.
7. **Rollback:** point `bin/xgpt` back to the previous launcher (the backup manifest records the previous PATH line). The new engine directory can stay; it is inert.

**Fix required before Phase 2:** `Core/scripts/install-opencode-termux.sh` must stop writing `~/.config/opencode/cli.json` (finding F-OC-2). A test asserts that the script's global-config write is behind an explicit flag, default off.

**Fix required in the bridge:** `providers/opencode_bridge.py` uses OpenCode as a model source (F-ROUTER-2). It is kept during Phase 2 with its existing tests, then retired in Phase 5 once the FreeToken adapter covers its use.

### Phase 3 — FreeToken source integration
1. **Pin** upstream: repository `https://github.com/V-Groups-Foundations/freetoken.git`, branch `master`, commit `a35bcf917b95aa95315f473a71fe48ec1d4d9fb8` (MIT). Record the pin in `opencode/freetoken/PIN.json` (committed) with `commit`, `license`, `fetched_at`, `sha256` of the archive.
2. **Fetch** by `git clone` (or the codeload archive for the same commit) into `~/work/XGPT/opencode/freetoken/`. Verify `HEAD == pin`. **Do not run `install.sh`.**
3. **Install** with `npm ci` against upstream's `package-lock.json` on Node 20.19.2 (device) and Node 22 (sandbox, for a first proof). Node 20.9+ is the upstream floor.
4. **Patch** (optional, documented, tested): config-path override for `bin/freetoken.mjs:20` (`~/.freetoken/config.json`) and the Desktop folder behaviour (`bin/freetoken.mjs:27–30`). The patch lives in `opencode/freetoken/patches/` (committed), applied with `git apply --check` first. A unit test asserts the default is unchanged when the override is absent.
5. **Secrets:** `.env.local` is generated once with new random `AUTH_SECRET` and `VAULT_MASTER_KEY` (32 random bytes, base64), `chmod 600`, under `~/work/XGPT/runtime/secrets/freetoken.env`, and linked into the app dir. An existing file is never overwritten. The file is never printed.
6. **Data:** `DATABASE_URL=pglite:~/work/XGPT/runtime/state/freetoken/db`. Only one FreeToken process may use it (upstream lock file `<dir>.lock`).
7. **Run:** `next start` bound to `127.0.0.1` on a free port recorded in state. Do not use `next dev` for the service.
8. **Verify:** dashboard HTTP 200 on the loopback port; API health; model list; real generation; real tool call (phase 5 tests).
9. **Rollback:** stop the process; remove only the directories listed in the manifest (`opencode/freetoken/` if created by this phase). Secrets stay in place unless the user asks to remove them.

### Phase 4 — Runtime manager
- Consolidate `runtime.py`, `core/runtime_supervisor.py`, and `launcher.py` runtime code behind one module with: `start`, `stop`, `restart`, `status`, `health`, `logs`, `pid`, `port`, `version`, `provider_status`, `model_readiness`, `recovery_state`.
- Single-instance lock; command-line verification before signalling; readiness by health probe.
- Tests first: start, stop, restart, duplicate start refused, crash detection, stale PID cleared, port conflict reported (not hidden).
- Existing `launcher.py` commands keep working during the transition (they call the new module).

### Phase 5 — Model router and FreeToken adapter
- Add `providers/adapters/freetoken.py` reusing `openai_compatible.py` (base URL = loopback FreeToken, token from secret file).
- Add the capability gate (tool-call probe), circuit breaker, bounded fallback, session affinity, and `RouteSwitch` audit.
- `auto-smart` and `auto-fast` become XGPT policy names; FreeToken receives the resolved model id.
- Retire `opencode_bridge.py` after the FreeToken adapter passes the same behavioural tests (completion, streaming, tool call).

### Phase 6 — Persian intent and planner
- Fix F-INTENT-2, -3, -4 (polarity pass, model switch intent). Remove the strict xfail markers in `Core/tests/test_persian_mission_cases.py` as each is fixed (the suite fails on XPASS until the marker is removed, which is intentional).
- Add the planner (`core/planner/`) with steps, scopes, approvals, expected results.
- Add Persian acceptance cases beyond the seven in the mission, including typos and mixed Persian/English input.

### Phase 7 — Android consolidation and device diagnostics
- Decide D1 (which app is the product). Merge Shizuku/accessibility adapters. Preserve both package IDs' data until the user approves removing the other app.
- Shizuku state machine, ADB diagnostics, Termux:API probes: device-side test scripts under `tests/device/`.

### Phase 8 — MCP registry
- Registry module, explicit registration, least-privilege scopes, discovery and invocation tested separately, invocation logs, timeouts, enable/disable.

### Phase 9 — XGPT terminal
- ZSH, syntax highlighting, autosuggestions, Persian UTF-8 font, prompt, git status, status line, history search, tmux sessions.
- **Rules:** do not replace Termux binaries; do not overwrite the tmux executable; back up `~/.zshrc`, `~/.bashrc`, `~/.profile` before any change; add config as a sourced file with a marker block.

### Phase 10 — Recovery controller
- Bounded loop, backups, approvals for sensitive changes, repair history, recovery report.

## 3. Rollback matrix

| Phase | Reversible by | Data-safe? |
|---|---|---|
| 0 | `git revert` | yes (no device change) |
| 1 | manifest-driven `repair-xgpt.sh --rollback` | yes (removes only created paths) |
| 2 | point `bin/xgpt` to the previous launcher; keep engine dir | yes (global config never written) |
| 3 | stop service; remove `opencode/freetoken/` if created | yes (secrets kept unless asked) |
| 4 | restore previous `launcher.py` path (commit revert) | yes |
| 5 | disable the adapter flag; re-enable `opencode_bridge` until removal | yes |
| 6 | commit revert; xfail markers restored | yes |
| 7 | keep both apps installed; no uninstall without approval | yes |
| 8 | disable MCP servers (registry flag) | yes |
| 9 | remove the sourced config block (marker) | yes (backups of rc files) |
| 10 | disable the controller flag | yes |

## 4. Open decisions (must be answered before the phase that needs them)

- **D1** — Which Android app is the product: `android/` or `Core/android-companion/` (Phase 7).
- **D2** — Is `~/work/XGPT/` the repo checkout or an install prefix (Phase 1).
- **D3** — OpenCode → FreeToken direct, or through the XGPT router (Phase 5).
- **D4** — OpenCode engine source and version: npm package versus Termux package (Phase 2; needs a metadata inspection on the device or a registry check).
- **D5** — Whether `xgpt` may replace `bin/` launcher PATH entries in `~/.bashrc`/`~/.zshrc` automatically, or only print the change for the user to approve (Phase 2).
